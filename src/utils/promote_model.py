"""
Promote the latest candidate model to a specified MLflow Registry stage.
Called from `.github/workflows/model-retrain.yml` after the promotion
gate (`verify_model_gate.py`) has passed.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys

logger = logging.getLogger("workforce.utils.promote")


def promote(stage: str) -> int:
    try:
        import mlflow                                  # type: ignore
        from mlflow.tracking import MlflowClient       # type: ignore
    except ImportError:
        logger.error("mlflow is not installed.")
        return 2

    host = os.environ.get("DATABRICKS_HOST")
    token = os.environ.get("DATABRICKS_TOKEN")
    if not host or not token:
        logger.error("DATABRICKS_HOST and DATABRICKS_TOKEN must be set.")
        return 2

    mlflow.set_tracking_uri(f"databricks://{host}")
    client = MlflowClient()
    name = "wfp_attrition_classifier"

    candidate_versions = [
        v for v in client.search_model_versions(f"name='{name}'")
        if v.current_stage in ("None", "Staging")
    ]
    if not candidate_versions:
        logger.error("No candidate model version found.")
        return 1

    candidate = max(candidate_versions, key=lambda v: int(v.version))

    client.transition_model_version_stage(
        name=name,
        version=candidate.version,
        stage=stage,
        archive_existing_versions=True,
    )
    logger.info("Promoted version %s to stage %s.", candidate.version, stage)
    return 0


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage", default="Production",
                        choices=["Staging", "Production", "Archived"])
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s | %(levelname)s | %(message)s")
    sys.exit(promote(args.stage))


if __name__ == "__main__":
    main()
