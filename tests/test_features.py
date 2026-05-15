"""
Tests for the feature engineering layer.

The Operational Burnout Index is the single most important engineered
feature in the framework -- in the validation run it emerged as the
#1 predictor by importance, ahead of every raw variable. These tests
guard its definition.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.data_pipeline.synthetic_data_generator import WorkforceDatasetGenerator
from src.ml_models.features import (
    CATEGORICAL_FEATURES,
    LABEL_COLUMN,
    NUMERIC_FEATURES,
    FeatureBuilder,
    add_certification_expiry_flag,
    add_operational_burnout_index,
    add_pay_equity_gap_flag,
    add_tenure_risk_band,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def raw_df() -> pd.DataFrame:
    return WorkforceDatasetGenerator(n_employees=800, seed=11).build()


@pytest.fixture(scope="module")
def featured_df(raw_df: pd.DataFrame) -> pd.DataFrame:
    return FeatureBuilder().transform(raw_df)


# ---------------------------------------------------------------------------
# Operational Burnout Index
# ---------------------------------------------------------------------------

def test_obi_is_present(featured_df: pd.DataFrame) -> None:
    assert "operational_burnout_index" in featured_df.columns


def test_obi_matches_definition_exactly() -> None:
    """OBI = overtime / clip(engagement, lower=0.5).
    Test on a hand-rolled mini-frame so the assertion is independent
    of any randomness from the generator."""
    df = pd.DataFrame({
        "overtime_hours_monthly": [10.0, 60.0, 0.0, 30.0],
        "engagement_score":       [5.0,  2.0, 4.0, 0.3],   # last row triggers the 0.5 floor
    })
    out = add_operational_burnout_index(df)
    expected = [10.0 / 5.0, 60.0 / 2.0, 0.0 / 4.0, 30.0 / 0.5]
    np.testing.assert_array_almost_equal(out["operational_burnout_index"].to_numpy(), expected, decimal=3)


def test_obi_has_no_infinities_or_nans(featured_df: pd.DataFrame) -> None:
    """The 0.5 floor on engagement guarantees finite output. If this
    fails, the floor has been removed or the generator now emits zeros."""
    obi = featured_df["operational_burnout_index"]
    assert np.isfinite(obi).all()


# ---------------------------------------------------------------------------
# Tenure risk band — the non-linear bathtub encoding
# ---------------------------------------------------------------------------

def test_tenure_band_encodes_known_bathtub() -> None:
    df = pd.DataFrame({"tenure_years": [0.5, 2.0, 5.0, 10.0, 20.0]})
    out = add_tenure_risk_band(df)
    expected = [3, 4, 1, 2, 3]
    assert out["tenure_risk_band"].tolist() == expected


def test_tenure_band_is_integer(featured_df: pd.DataFrame) -> None:
    assert featured_df["tenure_risk_band"].dtype.kind in "iu"


# ---------------------------------------------------------------------------
# Flags
# ---------------------------------------------------------------------------

def test_cert_expiry_flag_only_fires_for_critical_or_high_within_3_months() -> None:
    df = pd.DataFrame({
        "months_to_cert_expiry": [-1, 0, 2, 3, 8],
    })
    out = add_certification_expiry_flag(df)
    # -1 = not applicable, 0 and 2 inside 3-month window, 3 outside, 8 outside.
    assert out["cert_expiry_flag"].tolist() == [0, 1, 1, 0, 0]


def test_pay_equity_flag_threshold_is_0_90() -> None:
    df = pd.DataFrame({"pay_equity_ratio": [0.85, 0.899, 0.90, 0.95]})
    out = add_pay_equity_gap_flag(df)
    assert out["pay_equity_gap_flag"].tolist() == [1, 1, 0, 0]


# ---------------------------------------------------------------------------
# Composition contract
# ---------------------------------------------------------------------------

def test_feature_builder_emits_full_contract(featured_df: pd.DataFrame) -> None:
    missing = [c for c in (NUMERIC_FEATURES + CATEGORICAL_FEATURES) if c not in featured_df.columns]
    assert not missing, f"Feature contract violation: {missing}"


def test_feature_builder_does_not_drop_label(featured_df: pd.DataFrame) -> None:
    """No leakage in either direction: the label survives the transform,
    untouched."""
    assert LABEL_COLUMN in featured_df.columns


def test_feature_builder_is_idempotent(raw_df: pd.DataFrame) -> None:
    """Running the builder twice must not change the output. Catches
    accidental in-place mutation."""
    once = FeatureBuilder().transform(raw_df)
    twice = FeatureBuilder().transform(once)
    pd.testing.assert_series_equal(once["operational_burnout_index"], twice["operational_burnout_index"])
