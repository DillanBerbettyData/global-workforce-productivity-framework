"""
Model promotion gate — verifies the latest candidate model beats the
current production model on both discrimination (ROC-AUC) and calibration
(Brier score) before allowing promotion. Run from CI.

Philosophy: "promotion by replacement" is a process risk. A new model can
look better on one metric while quietly degrading on another. The gate
makes every metric trade-off explicit and refuses silent regressions.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys

logger = logging.getLogger("workforce.utils.gate")


def verify_gate(min_roc_auc_uplift: float, max_brier_delta_pct: float) -> int:
    """Compare the latest candidate to the current production model in
    the MLflow registry. Exit code 0 means promote; non-zero means hold."""

    try:
        import mlflow                                    # type: ignore
        from mlflow.tracking import MlflowClient         # type: ignore
    except ImportError:
        logger.error("mlflow is not installed. Install with `pip install mlflow`.")
        return 2

    host = os.environ.get("DATABRICKS_HOST")
    token = os.environ.get("DATABRICKS_TOKEN")
    if not host or not token:
        logger.error("DATABRICKS_HOST and DATABRICKS_TOKEN must be set.")
        return 2

    mlflow.set_tracking_uri(f"databricks://{host}")
    client = MlflowClient()
    model_name = "wfp_attrition_classifier"

    prod_versions = [v for v in client.search_model_versions(f"name='{model_name}'")
                     if v.current_stage == "Production"]
    candidate_versions = [v for v in client.search_model_versions(f"name='{model_name}'")
                          if v.current_stage in ("None", "Staging")]

    if not candidate_versions:
        logger.error("No candidate model versions found.")
        return 1

    candidate = max(candidate_versions, key=lambda v: int(v.version))
    candidate_run = client.get_run(candidate.run_id)
    candidate_auc = candidate_run.data.metrics.get("holdout_roc_auc")
    candidate_brier = candidate_run.data.metrics.get("holdout_brier")

    if not prod_versions:
        # First-ever promotion. Apply absolute thresholds.
        logger.info("No production model yet; applying absolute floor.")
        if candidate_auc is None or candidate_auc < 0.65:
            logger.error("Candidate ROC-AUC %.4f below operational floor 0.65", candidate_auc or 0)
            return 1
        return 0

    prod = prod_versions[0]
    prod_run = client.get_run(prod.run_id)
    prod_auc = prod_run.data.metrics.get("holdout_roc_auc")
    prod_brier = prod_run.data.metrics.get("holdout_brier")

    if candidate_auc is None or prod_auc is None or candidate_brier is None or prod_brier is None:
        logger.error("Missing metrics on one of the runs; refusing promotion.")
        return 1

    auc_uplift = candidate_auc - prod_auc
    brier_delta_pct = (candidate_brier - prod_brier) / prod_brier * 100.0

    logger.info("ROC-AUC: prod=%.4f, candidate=%.4f, uplift=%.4f (require >= %.4f)",
                prod_auc, candidate_auc, auc_uplift, min_roc_auc_uplift)
    logger.info("Brier:   prod=%.4f, candidate=%.4f, delta=%+.2f%% (require <= %+.2f%%)",
                prod_brier, candidate_brier, brier_delta_pct, max_brier_delta_pct)

    if auc_uplift < min_roc_auc_uplift:
        logger.error("Promotion blocked: ROC-AUC uplift insufficient.")
        return 1
    if brier_delta_pct > max_brier_delta_pct:
        logger.error("Promotion blocked: Brier score regression beyond tolerance.")
        return 1

    logger.info("Gate passed; candidate version %s eligible for promotion.", candidate.version)
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Model promotion gate.")
    parser.add_argument("--min-roc-auc-uplift", type=float, default=0.01)
    parser.add_argument("--max-brier-delta-pct", type=float, default=5.0)
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s | %(levelname)s | %(message)s")
    sys.exit(verify_gate(args.min_roc_auc_uplift, args.max_brier_delta_pct))


if __name__ == "__main__":
    main()
