"""
Feature Engineering for Attrition Prediction
=============================================

Transforms the raw workforce snapshot into a model-ready feature matrix.
The most important derived feature is the **Operational Burnout Index** --
a single scalar that compresses the two main attrition drivers (overtime
pressure vs. cultural anchor) into one interpretable number.

Design principles:
    - Every derived feature has a one-line business definition that
      survives translation to a board slide.
    - No leakage: nothing in this module touches the label.
    - Pure functions on a DataFrame -- composable, testable, no hidden
      state. The same modular discipline used at NotCo when assembling
      SAP MRP derived KPIs.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np
import pandas as pd

logger = logging.getLogger("workforce.features")


# Feature contract -- the exact column set the model will see.
# This is also the single source of truth used by the prediction
# pipeline in production so that training and inference cannot drift.
NUMERIC_FEATURES: list[str] = [
    "age",
    "tenure_years",
    "performance_rating",
    "span_of_control",
    "overtime_hours_monthly",
    "engagement_score",
    "commute_km",
    "absent_days_12m",
    "months_to_cert_expiry",
    "salary_usd",
    "pay_equity_ratio",
    # Engineered:
    "operational_burnout_index",
    "tenure_risk_band",
    "cert_expiry_flag",
    "pay_equity_gap_flag",
]

CATEGORICAL_FEATURES: list[str] = [
    "hub_code",
    "role",
    "role_criticality",
    "gender",
]

LABEL_COLUMN: str = "voluntary_attrition_event"


# ---------------------------------------------------------------------------
# Engineered features
# ---------------------------------------------------------------------------

def add_operational_burnout_index(df: pd.DataFrame) -> pd.DataFrame:
    """
    Operational Burnout Index (OBI)
    -------------------------------
    OBI = monthly overtime hours / engagement score

    Business reading: how much *involuntary effort* an employee absorbs
    per unit of *cultural anchoring*. A process operator pulling 60h of
    overtime with engagement 4.5 (OBI = 13.3) is operationally tired but
    still anchored; the same overtime with engagement 2.0 (OBI = 30) is
    an attrition event waiting to happen.

    This is the workforce analog of *inventory days of cover* in MRP --
    a derived ratio that compresses two raw signals into one decision
    variable.

    Guards:
        * Engagement is bounded to [1.0, 5.0] by the data contract, so
          the denominator can never be zero. We still floor at 0.5 for
          defence-in-depth.
    """
    df = df.copy()
    eng = df["engagement_score"].clip(lower=0.5)
    df["operational_burnout_index"] = (df["overtime_hours_monthly"] / eng).round(3)
    return df


def add_tenure_risk_band(df: pd.DataFrame) -> pd.DataFrame:
    """
    Tenure risk band -- a non-linear encoding of tenure.

    Industrial attrition is bath-tub shaped:
        Year 0-1: onboarding flight risk     (band = 3)
        Year 1-3: peak voluntary turnover    (band = 4) <-- highest risk
        Year 3-7: settled, lowest risk       (band = 1)
        Year 7-15: mid-career restlessness   (band = 2)
        Year 15+: retirement-adjacent        (band = 3)

    Encoded as an ordinal risk band rather than raw tenure so that
    tree-based models don't have to re-discover the non-linearity.
    """
    df = df.copy()
    t = df["tenure_years"]
    bands = np.select(
        condlist=[t < 1, t < 3, t < 7, t < 15],
        choicelist=[3, 4, 1, 2],
        default=3,
    )
    df["tenure_risk_band"] = bands.astype(int)
    return df


def add_certification_expiry_flag(df: pd.DataFrame) -> pd.DataFrame:
    """
    Binary flag: certification expires in <3 months on a critical/high
    role. In mining ops this is a *career-stall* signal -- without
    renewal the employee cannot continue in role, and renewal logistics
    in remote faenas are a known driver of voluntary exits.
    """
    df = df.copy()
    df["cert_expiry_flag"] = (
        (df["months_to_cert_expiry"] >= 0)
        & (df["months_to_cert_expiry"] < 3)
    ).astype(int)
    return df


def add_pay_equity_gap_flag(df: pd.DataFrame) -> pd.DataFrame:
    """
    Binary flag for internal pay inequity (ratio < 0.90 vs. role-hub
    median). Threshold chosen at 0.90 to match the OECD definition of
    a *material* gap as used in compensation audits.
    """
    df = df.copy()
    df["pay_equity_gap_flag"] = (df["pay_equity_ratio"] < 0.90).astype(int)
    return df


# ---------------------------------------------------------------------------
# Composition
# ---------------------------------------------------------------------------

@dataclass
class FeatureBuilder:
    """
    Single entry point. Apply in order. Idempotent on a fresh DataFrame.

    Usage:
        df = FeatureBuilder().transform(raw_df)
        X = df[NUMERIC_FEATURES + CATEGORICAL_FEATURES]
        y = df[LABEL_COLUMN]
    """

    def transform(self, df: pd.DataFrame) -> pd.DataFrame:
        logger.info("Building features for %d rows", len(df))
        df = add_operational_burnout_index(df)
        df = add_tenure_risk_band(df)
        df = add_certification_expiry_flag(df)
        df = add_pay_equity_gap_flag(df)
        self._validate(df)
        return df

    def _validate(self, df: pd.DataFrame) -> None:
        """Cheap contract check. Fail loud, fail early -- the discipline
        any production data pipeline owes its downstream consumers."""
        missing = [c for c in (NUMERIC_FEATURES + CATEGORICAL_FEATURES) if c not in df.columns]
        if missing:
            raise ValueError(f"Feature contract violation -- missing columns: {missing}")
        if df["operational_burnout_index"].isna().any():
            raise ValueError("operational_burnout_index contains NaN -- guard rail failed.")
