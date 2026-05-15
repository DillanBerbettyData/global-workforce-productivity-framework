"""
Attrition Predictor
====================

Object-oriented classifier wrapping a Gradient Boosting model with the
full lifecycle: fit, evaluate, persist, score.

Why Gradient Boosting (and not deep learning):
    - Tabular data, ~8k rows, mixed types -> GBDTs dominate this regime.
    - Native handling of non-linear interactions (overtime x engagement)
      without manual interaction terms.
    - SHAP decomposition is mature and interpretable to non-technical
      leaders -- the HRBP must be able to read the explanation.
    - Trains in seconds on a Databricks single-node cluster.

The class follows the scikit-learn estimator contract (fit/predict/
predict_proba) so it slots into MLflow, sklearn pipelines and the
Databricks Model Registry without adaptation.

Industrial Engineering note: this is a *capacity-planning oracle*, not
a curiosity tool. Every output of this model feeds the reorder-point
calculation in `docs/mrp-analogy.md`, so calibration matters as much
as discrimination -- which is why we report both ROC-AUC and a
calibration-aware metric (Brier score) in the evaluation block.
"""

from __future__ import annotations

import argparse
import json
import logging
import pickle
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import GradientBoostingClassifier
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    classification_report,
    confusion_matrix,
    precision_recall_fscore_support,
    roc_auc_score,
)
from sklearn.model_selection import StratifiedKFold, cross_val_score, train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from src.ml_models.features import (
    CATEGORICAL_FEATURES,
    LABEL_COLUMN,
    NUMERIC_FEATURES,
    FeatureBuilder,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(name)s | %(levelname)s | %(message)s",
)
logger = logging.getLogger("workforce.model")


# ---------------------------------------------------------------------------
# Hyperparameters -- centralized so any change is reviewed in code, never
# adjusted from a notebook cell that nobody can find six months later.
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ModelConfig:
    n_estimators: int = 300
    learning_rate: float = 0.05
    max_depth: int = 4
    min_samples_leaf: int = 25
    subsample: float = 0.85
    random_state: int = 42
    # Operational tolerance: the cost of missing a true attrition event
    # (false negative) is higher than the cost of a false positive,
    # because a missed event triggers the long-lead-time hiring crisis.
    # We will report metrics at multiple thresholds and pick the one
    # that maximises recall subject to precision >= 0.55.
    target_precision_floor: float = 0.55


# ---------------------------------------------------------------------------
# Model
# ---------------------------------------------------------------------------

@dataclass
class AttritionPredictor:
    """
    Pipeline:
        ColumnTransformer
            ├── numeric    -> StandardScaler
            └── categorical -> OneHotEncoder(handle_unknown='ignore')
        └── GradientBoostingClassifier
    """

    config: ModelConfig = field(default_factory=ModelConfig)
    pipeline: Pipeline | None = None
    feature_importance_: pd.DataFrame | None = None
    best_threshold_: float | None = None
    eval_report_: dict[str, Any] | None = None

    # -- public API ------------------------------------------------------

    def fit(self, df: pd.DataFrame) -> AttritionPredictor:
        """Train on a feature-built DataFrame containing all NUMERIC,
        CATEGORICAL and LABEL columns. Returns self (sklearn convention)."""
        logger.info("Fitting attrition model on %d rows", len(df))

        X = df[NUMERIC_FEATURES + CATEGORICAL_FEATURES]
        y = df[LABEL_COLUMN].astype(int)

        X_tr, X_te, y_tr, y_te = train_test_split(
            X, y, test_size=0.25, stratify=y, random_state=self.config.random_state
        )

        self.pipeline = self._build_pipeline()

        # Cross-validated ROC-AUC on the training fold -- catches overfit
        # at training time, before the hold-out is touched.
        cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=self.config.random_state)
        cv_auc = cross_val_score(self.pipeline, X_tr, y_tr, cv=cv, scoring="roc_auc")
        logger.info("CV ROC-AUC | mean=%.4f | std=%.4f", cv_auc.mean(), cv_auc.std())

        self.pipeline.fit(X_tr, y_tr)
        self._evaluate(X_te, y_te, cv_auc)
        self._compute_feature_importance(X_tr)

        return self

    def predict_proba(self, df: pd.DataFrame) -> np.ndarray:
        """Probability of voluntary attrition for each row. This is the
        primary output consumed by the MRP reorder-point calculation."""
        self._require_fitted()
        return self.pipeline.predict_proba(df[NUMERIC_FEATURES + CATEGORICAL_FEATURES])[:, 1]

    def predict(self, df: pd.DataFrame, threshold: float | None = None) -> np.ndarray:
        """Binary classification at the chosen operational threshold.
        Defaults to the threshold learned during evaluation that meets
        the precision floor."""
        self._require_fitted()
        thr = threshold if threshold is not None else self.best_threshold_ or 0.5
        return (self.predict_proba(df) >= thr).astype(int)

    def save(self, path: Path) -> None:
        """Persist the model and the evaluation report. Two files so the
        report can be diffed in code review without unpickling."""
        self._require_fitted()
        path = Path(path)
        path.mkdir(parents=True, exist_ok=True)

        with open(path / "model.pkl", "wb") as f:
            pickle.dump(self.pipeline, f)

        with open(path / "evaluation_report.json", "w") as f:
            json.dump(self.eval_report_, f, indent=2, default=float)

        self.feature_importance_.to_csv(path / "feature_importance.csv", index=False)
        logger.info("Persisted model artifacts to %s", path)

    # -- internals -------------------------------------------------------

    def _build_pipeline(self) -> Pipeline:
        numeric_pipe = StandardScaler()
        # sklearn >=1.2 ships OneHotEncoder with `sparse_output`; older
        # versions use `sparse`. Adapt at construction time so the same
        # repository works against Databricks 13.x and 14.x runtimes.
        try:
            cat_pipe = OneHotEncoder(handle_unknown="ignore", sparse_output=False)
        except TypeError:  # pragma: no cover -- legacy sklearn
            cat_pipe = OneHotEncoder(handle_unknown="ignore", sparse=False)

        preproc = ColumnTransformer(
            transformers=[
                ("num", numeric_pipe, NUMERIC_FEATURES),
                ("cat", cat_pipe, CATEGORICAL_FEATURES),
            ],
            remainder="drop",
            verbose_feature_names_out=False,
        )

        clf = GradientBoostingClassifier(
            n_estimators=self.config.n_estimators,
            learning_rate=self.config.learning_rate,
            max_depth=self.config.max_depth,
            min_samples_leaf=self.config.min_samples_leaf,
            subsample=self.config.subsample,
            random_state=self.config.random_state,
        )

        return Pipeline(steps=[("preproc", preproc), ("clf", clf)])

    def _evaluate(self, X_te: pd.DataFrame, y_te: pd.Series, cv_auc: np.ndarray) -> None:
        """Hold-out evaluation. We report a *suite* of metrics because
        no single number captures the trade-off the business cares about."""
        proba = self.pipeline.predict_proba(X_te)[:, 1]
        roc = roc_auc_score(y_te, proba)
        pr_auc = average_precision_score(y_te, proba)
        brier = brier_score_loss(y_te, proba)

        # Threshold sweep -- pick the threshold that maximises recall
        # subject to the precision floor (operational constraint).
        thresholds = np.linspace(0.05, 0.95, 91)
        sweep = []
        for t in thresholds:
            pred = (proba >= t).astype(int)
            p, r, f1, _ = precision_recall_fscore_support(
                y_te, pred, average="binary", zero_division=0
            )
            sweep.append({"threshold": float(t), "precision": float(p),
                          "recall": float(r), "f1": float(f1)})

        sweep_df = pd.DataFrame(sweep)
        eligible = sweep_df[sweep_df["precision"] >= self.config.target_precision_floor]
        if eligible.empty:
            # Floor not reachable -> fall back to max F1.
            best = sweep_df.loc[sweep_df["f1"].idxmax()]
        else:
            best = eligible.loc[eligible["recall"].idxmax()]
        self.best_threshold_ = float(best["threshold"])

        pred_final = (proba >= self.best_threshold_).astype(int)

        self.eval_report_ = {
            "cv_roc_auc_mean": float(cv_auc.mean()),
            "cv_roc_auc_std": float(cv_auc.std()),
            "holdout_roc_auc": float(roc),
            "holdout_pr_auc": float(pr_auc),
            "holdout_brier_score": float(brier),
            "operational_threshold": self.best_threshold_,
            "operational_metrics": {
                "precision": float(best["precision"]),
                "recall": float(best["recall"]),
                "f1": float(best["f1"]),
            },
            "confusion_matrix_at_op_threshold":
                confusion_matrix(y_te, pred_final).tolist(),
            "classification_report":
                classification_report(y_te, pred_final, output_dict=True, zero_division=0),
            "config": self.config.__dict__,
        }

        logger.info(
            "Hold-out | ROC-AUC=%.4f | PR-AUC=%.4f | Brier=%.4f | thr=%.2f | "
            "P=%.3f R=%.3f F1=%.3f",
            roc, pr_auc, brier, self.best_threshold_,
            best["precision"], best["recall"], best["f1"],
        )

    def _compute_feature_importance(self, X_tr: pd.DataFrame) -> None:
        """Mean decrease in impurity from the booster, mapped back to
        the post-OHE column names. Sorted descending. This is what the
        HRBP reads in the dashboard."""
        clf: GradientBoostingClassifier = self.pipeline.named_steps["clf"]
        preproc: ColumnTransformer = self.pipeline.named_steps["preproc"]
        feature_names = preproc.get_feature_names_out().tolist()

        imp = pd.DataFrame({
            "feature": feature_names,
            "importance": clf.feature_importances_,
        }).sort_values("importance", ascending=False).reset_index(drop=True)

        self.feature_importance_ = imp
        logger.info("Top 10 features by importance:\n%s", imp.head(10).to_string(index=False))

    def _require_fitted(self) -> None:
        if self.pipeline is None:
            raise RuntimeError("Model is not fitted. Call .fit(df) first.")


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="Train attrition predictor.")
    parser.add_argument("--data", type=Path, required=True,
                        help="Path to workforce parquet/csv.")
    parser.add_argument("--output", type=Path, default=Path("models/"),
                        help="Directory to write model artifacts to.")
    args = parser.parse_args()

    if args.data.suffix == ".csv":
        df_raw = pd.read_csv(args.data)
    else:
        df_raw = pd.read_parquet(args.data)

    df = FeatureBuilder().transform(df_raw)

    model = AttritionPredictor().fit(df)
    model.save(args.output)


if __name__ == "__main__":
    main()
