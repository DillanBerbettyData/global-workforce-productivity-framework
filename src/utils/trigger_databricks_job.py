"""
Utility module — Databricks Workflow trigger.

Called from `.github/workflows/model-retrain.yml` to kick off the monthly
attrition-model retraining job. Stays deliberately small: this is glue,
not application logic.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time

logger = logging.getLogger("workforce.utils.trigger")


def trigger_job(job_id: str, wait: bool, timeout_minutes: int) -> int:
    """Trigger a Databricks job by ID, optionally waiting for completion.

    Returns the run lifecycle exit code: 0 = SUCCESS, non-zero = failure.
    """
    try:
        # Local import so the CLI works in linting/test environments where
        # the Databricks SDK is not installed.
        from databricks.sdk import WorkspaceClient        # type: ignore
        from databricks.sdk.service.jobs import RunLifeCycleState  # type: ignore
    except ImportError:
        logger.error(
            "databricks-sdk is not installed. Install with `pip install databricks-sdk`."
        )
        return 2

    host = os.environ.get("DATABRICKS_HOST")
    token = os.environ.get("DATABRICKS_TOKEN")
    if not host or not token:
        logger.error("DATABRICKS_HOST and DATABRICKS_TOKEN must be set.")
        return 2

    client = WorkspaceClient(host=host, token=token)
    run = client.jobs.run_now(job_id=int(job_id))
    logger.info("Triggered Databricks job %s, run_id=%s", job_id, run.run_id)

    if not wait:
        return 0

    deadline = time.time() + timeout_minutes * 60
    while time.time() < deadline:
        info = client.jobs.get_run(run_id=run.run_id)
        state = info.state.life_cycle_state
        logger.info("Run %s state: %s", run.run_id, state)
        if state == RunLifeCycleState.TERMINATED:
            result = info.state.result_state
            logger.info("Run %s terminated with result %s", run.run_id, result)
            return 0 if str(result) == "SUCCESS" else 1
        if state in (RunLifeCycleState.INTERNAL_ERROR, RunLifeCycleState.SKIPPED):
            return 1
        time.sleep(20)

    logger.error("Timeout waiting for run %s after %d minutes", run.run_id, timeout_minutes)
    return 3


def main() -> None:
    parser = argparse.ArgumentParser(description="Trigger a Databricks Workflow.")
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--wait", action="store_true")
    parser.add_argument("--timeout-minutes", type=int, default=25)
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s | %(levelname)s | %(message)s")
    sys.exit(trigger_job(args.job_id, args.wait, args.timeout_minutes))


if __name__ == "__main__":
    main()
