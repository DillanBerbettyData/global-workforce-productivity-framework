"""
Tests for the synthetic workforce data generator.

These tests are not vanity. They guard the data contract that the
downstream ML pipeline, the SQL views, the Power Automate flow and the
DAX measures all silently depend on. A change to the generator that
breaks any of those columns must be caught here, in CI, on push.

Same discipline applied at NotCo: a malformed SAP MRP extract was a
five-figure problem the moment it reached Power BI. Catch it at the
source, in code review.
"""

from __future__ import annotations

import pandas as pd
import pytest

from src.data_pipeline.synthetic_data_generator import (
    HUBS,
    ROLE_CATALOG,
    WorkforceDatasetGenerator,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def small_dataset() -> pd.DataFrame:
    """A small, seeded dataset reused across tests. Module-scoped so we
    don't pay the generation cost in every test function."""
    return WorkforceDatasetGenerator(n_employees=1200, seed=7).build()


# ---------------------------------------------------------------------------
# Schema / contract tests
# ---------------------------------------------------------------------------

EXPECTED_COLUMNS: set[str] = {
    "employee_id", "hub_code", "country",
    "role", "role_criticality", "lead_time_months",
    "age", "tenure_years", "gender", "span_of_control", "performance_rating",
    "overtime_hours_monthly", "engagement_score", "commute_km",
    "absent_days_12m", "months_to_cert_expiry",
    "role_base_salary_usd", "salary_usd", "pay_equity_ratio",
    "attrition_probability_latent", "voluntary_attrition_event",
}


def test_schema_contract_is_stable(small_dataset: pd.DataFrame) -> None:
    """Every downstream artifact assumes this column set. Pin it."""
    missing = EXPECTED_COLUMNS - set(small_dataset.columns)
    extra = set(small_dataset.columns) - EXPECTED_COLUMNS
    assert not missing, f"Missing contract columns: {missing}"
    assert not extra, f"Unexpected columns (update contract intentionally): {extra}"


def test_row_count_matches_request() -> None:
    df = WorkforceDatasetGenerator(n_employees=2500, seed=42).build()
    assert len(df) == 2500


def test_no_nulls_in_label_or_keys(small_dataset: pd.DataFrame) -> None:
    for col in ("employee_id", "hub_code", "role", "voluntary_attrition_event"):
        assert small_dataset[col].notna().all(), f"Nulls in {col}"


def test_employee_ids_are_unique(small_dataset: pd.DataFrame) -> None:
    assert small_dataset["employee_id"].is_unique


# ---------------------------------------------------------------------------
# Reproducibility
# ---------------------------------------------------------------------------

def test_same_seed_yields_identical_output() -> None:
    """Reproducibility is the most boring property and the most important."""
    a = WorkforceDatasetGenerator(n_employees=500, seed=99).build()
    b = WorkforceDatasetGenerator(n_employees=500, seed=99).build()
    pd.testing.assert_frame_equal(a, b)


def test_different_seeds_yield_different_outputs() -> None:
    a = WorkforceDatasetGenerator(n_employees=500, seed=1).build()
    b = WorkforceDatasetGenerator(n_employees=500, seed=2).build()
    # We don't require every column to differ -- just that the overall
    # attrition realization isn't byte-identical.
    assert not a["voluntary_attrition_event"].equals(b["voluntary_attrition_event"])


# ---------------------------------------------------------------------------
# Domain / business-bias tests
# ---------------------------------------------------------------------------

def test_hub_shares_approximately_match_target() -> None:
    """The realized hub headcount must be within 1% of the target shares.
    Tolerance accounts for integer rounding across four hubs."""
    df = WorkforceDatasetGenerator(n_employees=10_000, seed=42).build()
    realized = df.groupby("hub_code").size() / len(df)
    target = pd.Series({h.code: h.headcount_share for h in HUBS}).rename_axis("hub_code")
    diff = (realized.sort_index() - target.sort_index()).abs()
    assert (diff < 0.01).all(), f"Hub share drift: {diff.to_dict()}"


def test_south_africa_has_highest_attrition() -> None:
    """The deliberate ZA pathology (high overtime + low engagement) must
    surface as the highest hub-level attrition rate. If this test fails
    the generator has lost its business signal -- ML will be flat."""
    df = WorkforceDatasetGenerator(n_employees=8000, seed=42).build()
    rates = df.groupby("hub_code")["voluntary_attrition_event"].mean()
    assert rates.idxmax() == "ZA", f"Expected ZA highest, got {rates.to_dict()}"


def test_greece_has_lowest_attrition() -> None:
    """The opposite tail: Greece has the lowest base rate plus the lowest
    overtime, so it must show the lowest realized attrition."""
    df = WorkforceDatasetGenerator(n_employees=8000, seed=42).build()
    rates = df.groupby("hub_code")["voluntary_attrition_event"].mean()
    assert rates.idxmin() == "GR", f"Expected GR lowest, got {rates.to_dict()}"


def test_global_attrition_rate_is_industrial_realistic() -> None:
    """Acceptable band: 12%-25%. Outside this band the ML problem becomes
    either trivial (>30%) or pathological (<5% positive class)."""
    df = WorkforceDatasetGenerator(n_employees=8000, seed=42).build()
    rate = df["voluntary_attrition_event"].mean()
    assert 0.12 <= rate <= 0.25, f"Attrition rate {rate:.3f} outside [0.12, 0.25]"


# ---------------------------------------------------------------------------
# Value-range / sanity tests
# ---------------------------------------------------------------------------

def test_engagement_score_is_bounded(small_dataset: pd.DataFrame) -> None:
    assert small_dataset["engagement_score"].between(1.0, 5.0).all()


def test_overtime_is_non_negative(small_dataset: pd.DataFrame) -> None:
    assert (small_dataset["overtime_hours_monthly"] >= 0).all()


def test_age_is_working_age(small_dataset: pd.DataFrame) -> None:
    assert small_dataset["age"].between(18, 70).all()


def test_pay_equity_ratio_is_positive(small_dataset: pd.DataFrame) -> None:
    assert (small_dataset["pay_equity_ratio"] > 0).all()


def test_only_supervisory_roles_have_span_of_control(small_dataset: pd.DataFrame) -> None:
    supervisory = {"Shift Supervisor", "Plant Manager", "HR Business Partner"}
    df = small_dataset
    non_sup = df[~df["role"].isin(supervisory)]
    assert (non_sup["span_of_control"] == 0).all()


def test_lead_time_matches_role_catalog(small_dataset: pd.DataFrame) -> None:
    """Lead time joined onto each row must equal the catalog value -- the
    data has not silently drifted from the role taxonomy."""
    catalog = {r["role"]: r["lead_time_months"] for r in ROLE_CATALOG}
    for role, lead in small_dataset.groupby("role")["lead_time_months"].first().items():
        assert lead == catalog[role], f"Lead time drift for role {role}"
