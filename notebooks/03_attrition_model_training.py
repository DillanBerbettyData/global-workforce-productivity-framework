# Databricks notebook source
# MAGIC %md
# MAGIC # Attrition Model — End-to-End Training & Evaluation
# MAGIC
# MAGIC **Audience**: People Analytics team, MLOps reviewer.
# MAGIC
# MAGIC **Purpose**: Single, reproducible notebook that pulls the latest Silver-layer
# MAGIC workforce snapshot, builds features, trains the Gradient Boosting attrition
# MAGIC classifier, evaluates it on a held-out stratified split, and (in the
# MAGIC production path) registers the model in MLflow.
# MAGIC
# MAGIC **Lineage**: the source of every cell is in `src/`. This notebook composes
# MAGIC them; it does not redefine them. The same code path is exercised by `pytest`
# MAGIC in CI and by the scheduled `model-retrain.yml` GitHub workflow. There is no
# MAGIC parallel training code that can drift.

# COMMAND ----------
# MAGIC %md
# MAGIC ## 1. Setup

# COMMAND ----------
# %pip install --quiet -r ../requirements.txt
# dbutils.library.restartPython()    # uncomment in a real Databricks run

# COMMAND ----------
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

# Ensure the repository root is on the path so `src` resolves both locally
# and on a Databricks Repos-backed notebook.
REPO_ROOT = Path.cwd().parent if "notebooks" in str(Path.cwd()) else Path.cwd()
sys.path.insert(0, str(REPO_ROOT))

from src.data_pipeline.synthetic_data_generator import WorkforceDatasetGenerator
from src.ml_models.attrition_predictor import AttritionPredictor, ModelConfig
from src.ml_models.features import FeatureBuilder

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")

# COMMAND ----------
# MAGIC %md
# MAGIC ## 2. Load workforce data
# MAGIC
# MAGIC In Databricks production this cell reads from the Silver layer:
# MAGIC
# MAGIC ```python
# MAGIC df = spark.read.table("main.wfp_silver.workforce_current_snapshot").toPandas()
# MAGIC ```
# MAGIC
# MAGIC In local / CI mode it regenerates the synthetic dataset deterministically.

# COMMAND ----------
USE_SYNTHETIC = os.getenv("DATABRICKS_RUNTIME_VERSION") is None

if USE_SYNTHETIC:
    df_raw = WorkforceDatasetGenerator(n_employees=8000, seed=42).build()
else:
    df_raw = (
        spark.read.table("main.wfp_silver.workforce_current_snapshot")  # noqa: F821
        .toPandas()
    )

print(f"Loaded {len(df_raw):,} employee snapshots.")
print(f"Active hubs: {sorted(df_raw['hub_code'].unique().tolist())}")
print(f"Global attrition rate: {df_raw['voluntary_attrition_event'].mean():.3f}")

# COMMAND ----------
# MAGIC %md
# MAGIC ## 3. Quick EDA — does the data carry the signal the model needs?

# COMMAND ----------
print("=== Attrition rate by hub ===")
print(
    df_raw.groupby(["hub_code", "country"])["voluntary_attrition_event"]
    .agg(["mean", "count"])
    .rename(columns={"mean": "attrition_rate", "count": "n_employees"})
    .round(3)
)

print("\n=== Attrition rate by role criticality ===")
print(
    df_raw.groupby("role_criticality")["voluntary_attrition_event"]
    .agg(["mean", "count"])
    .rename(columns={"mean": "attrition_rate", "count": "n_employees"})
    .round(3)
)

# COMMAND ----------
# MAGIC %md
# MAGIC **What we expect to see in the readout above**:
# MAGIC * Hub `ZA` (South Africa) has the highest attrition rate — the injected
# MAGIC   business pathology (high overtime + low engagement) is visible at the
# MAGIC   hub-aggregate level.
# MAGIC * Hub `GR` (Greece) has the lowest rate — best operational conditions.
# MAGIC
# MAGIC If the ZA/GR ordering is ever inverted in production data, this is *not*
# MAGIC a "data quality issue" — it is a strategic signal worth a separate
# MAGIC investigation. The notebook does not silently correct it.

# COMMAND ----------
# MAGIC %md
# MAGIC ## 4. Feature engineering

# COMMAND ----------
df = FeatureBuilder().transform(df_raw)

print("Engineered feature summary:")
print(df[["operational_burnout_index", "tenure_risk_band",
         "cert_expiry_flag", "pay_equity_gap_flag"]].describe().round(2))

# COMMAND ----------
# MAGIC %md
# MAGIC The Operational Burnout Index (`OBI = overtime / engagement`) is the
# MAGIC workforce analog of inventory-days-of-cover in MRP. Compresses two raw
# MAGIC signals (overtime pressure, cultural anchor) into one decision variable
# MAGIC that downstream stakeholders read directly.

# COMMAND ----------
# MAGIC %md
# MAGIC ## 5. Train the model

# COMMAND ----------
config = ModelConfig(
    n_estimators=300,
    learning_rate=0.05,
    max_depth=4,
    min_samples_leaf=25,
    subsample=0.85,
    random_state=42,
    target_precision_floor=0.55,
)

model = AttritionPredictor(config=config).fit(df)

# COMMAND ----------
# MAGIC %md
# MAGIC ## 6. Evaluation readout

# COMMAND ----------
import json
print(json.dumps(model.eval_report_, indent=2, default=float))

# COMMAND ----------
# MAGIC %md
# MAGIC ## 7. Feature importance — the story we will tell the HRBP

# COMMAND ----------
top_features = model.feature_importance_.head(10)
print(top_features.to_string(index=False))

# COMMAND ----------
# MAGIC %md
# MAGIC **Reading**: the `operational_burnout_index` should appear in the top 3
# MAGIC features. If it does not, the feature engineering layer has stopped
# MAGIC carrying its weight — investigate before promoting the model.
# MAGIC
# MAGIC The same review discipline applied at NotCo: a derived KPI that no longer
# MAGIC explains its parent variance must be either fixed or retired. There is no
# MAGIC third option.

# COMMAND ----------
# MAGIC %md
# MAGIC ## 8. Score employees — produce the artifact the MRP layer consumes

# COMMAND ----------
df["attrition_probability_pred"] = model.predict_proba(df)

# Aggregate to (hub, role) and SUM the probabilities — this is the expected
# attrition count A_pred(r, h) that feeds the workforce gap equation in
# fact_workforce_gap_projection.
agg = (
    df.groupby(["hub_code", "role"])
    .agg(
        n_employees=("employee_id", "count"),
        expected_attrition_count=("attrition_probability_pred", "sum"),
    )
    .round(2)
)
agg["expected_attrition_rate"] = (agg["expected_attrition_count"] / agg["n_employees"]).round(3)
print(agg.sort_values("expected_attrition_rate", ascending=False).head(15))

# COMMAND ----------
# MAGIC %md
# MAGIC ## 9. Persist (production path: MLflow registry)

# COMMAND ----------
if not USE_SYNTHETIC:
    import mlflow                                                # type: ignore
    mlflow.set_experiment("/People Analytics/AttritionClassifier")
    with mlflow.start_run(run_name="monthly_retrain"):
        mlflow.log_params(config.__dict__)
        mlflow.log_metrics({
            "holdout_roc_auc": model.eval_report_["holdout_roc_auc"],
            "holdout_pr_auc":  model.eval_report_["holdout_pr_auc"],
            "holdout_brier":   model.eval_report_["holdout_brier_score"],
        })
        mlflow.sklearn.log_model(model.pipeline, artifact_path="model",
                                 registered_model_name="wfp_attrition_classifier")
else:
    # Local mode: persist artifacts to disk for downstream notebooks / dashboards.
    out = REPO_ROOT / "models"
    out.mkdir(parents=True, exist_ok=True)
    model.save(out)
    print(f"Persisted artifacts to {out}")

# COMMAND ----------
# MAGIC %md
# MAGIC ## 10. Hand-off
# MAGIC
# MAGIC The next step in production is for the Databricks Workflow to:
# MAGIC 1. Score every active employee with the new model.
# MAGIC 2. Write the per-employee probabilities to `main.wfp_silver.attrition_scores`.
# MAGIC 3. Aggregate to (hub, role, horizon) into `fact_workforce_gap_projection`.
# MAGIC 4. Power BI Direct Lake picks up the refresh automatically.
# MAGIC 5. Power Automate alerts HRBPs on any new `Critical Stockout` row.
# MAGIC
# MAGIC None of those steps requires this notebook to be rerun — the artifact
# MAGIC handed off is a registered MLflow model, not a stateful notebook session.
