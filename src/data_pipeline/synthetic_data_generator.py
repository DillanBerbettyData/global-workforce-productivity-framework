"""
Synthetic Global Workforce Data Generator
==========================================

Generates a realistic, biased synthetic HR dataset for a multinational
chemical-mining operation with hubs in Chile, Greece, India and South Africa.

Design principles (Industrial Engineering optimization mindset):
    1. Reproducibility -- single seed governs the entire generation graph.
    2. Capacity-realistic distributions -- shift patterns, span of control,
       certification timelines reflect actual industrial operation constraints,
       not random noise.
    3. Deliberate, documented bias -- the generator injects plausible
       business pathologies (e.g. high overtime + low engagement in the
       South Africa hub) so that downstream ML has a real signal to find
       and the SHAP decomposition tells a defensible story.
    4. Single Responsibility -- each generator method produces one
       coherent dimension of the data. Composition happens in build().

Author: <candidate>
Target runtime: Databricks Runtime 14.3 LTS (pandas API on Spark compatible
                via .to_pandas_on_spark() if scaled out).
"""

from __future__ import annotations

import argparse
import logging
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

# -- Logging is configured at module level so this script behaves identically
# -- when invoked as a Databricks Job, a CLI script, or imported in a notebook.
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(name)s | %(levelname)s | %(message)s",
)
logger = logging.getLogger("workforce.synth")


# ---------------------------------------------------------------------------
# Domain configuration
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class HubProfile:
    """
    Operational profile of a single hub.

    Each numeric field is an *expected value* for the hub; the generator
    samples around it with hub-specific variance. Values are calibrated
    against publicly available industry benchmarks (BLS, INE Chile,
    Stats SA, Eurostat) and the candidate's field experience.
    """
    code: str
    country: str
    headcount_share: float        # share of total FTEs allocated here
    base_attrition: float         # annualized baseline voluntary attrition
    overtime_mean_hours: float    # monthly overtime hours, expected value
    overtime_std: float
    engagement_mean: float        # 1-5 Likert, expected hub mean
    engagement_std: float
    commute_km_mean: float
    salary_index: float           # multiplicative vs. global baseline 1.0
    critical_role_share: float    # share of FTEs in critical roles


# Hub calibration table. Each row encodes a plausible operational reality
# that the ML model must learn to disentangle.
HUBS: tuple[HubProfile, ...] = (
    HubProfile(  # Chile -- corporate + mining ops, anchor hub
        code="CL",
        country="Chile",
        headcount_share=0.42,
        base_attrition=0.11,
        overtime_mean_hours=28.0,
        overtime_std=10.0,
        engagement_mean=3.6,
        engagement_std=0.8,
        commute_km_mean=22.0,
        salary_index=1.00,
        critical_role_share=0.32,
    ),
    HubProfile(  # Greece -- logistics + iodine downstream
        code="GR",
        country="Greece",
        headcount_share=0.18,
        base_attrition=0.09,
        overtime_mean_hours=18.0,
        overtime_std=6.0,
        engagement_mean=3.8,
        engagement_std=0.7,
        commute_km_mean=14.0,
        salary_index=0.92,
        critical_role_share=0.24,
    ),
    HubProfile(  # India -- shared services + plant nutrition formulation
        code="IN",
        country="India",
        headcount_share=0.22,
        base_attrition=0.18,
        overtime_mean_hours=22.0,
        overtime_std=8.0,
        engagement_mean=3.4,
        engagement_std=0.9,
        commute_km_mean=28.0,
        salary_index=0.55,
        critical_role_share=0.20,
    ),
    HubProfile(  # South Africa -- mining ops, INJECTED BUSINESS PATHOLOGY:
        #   - elevated overtime
        #   - depressed engagement
        #   - elevated attrition baseline
        # The ML model should learn that the *combination* (not any single
        # variable) predicts elevated voluntary attrition risk.
        code="ZA",
        country="South Africa",
        headcount_share=0.18,
        base_attrition=0.21,
        overtime_mean_hours=42.0,
        overtime_std=14.0,
        engagement_mean=3.1,
        engagement_std=1.0,
        commute_km_mean=38.0,
        salary_index=0.78,
        critical_role_share=0.36,
    ),
)


# Role taxonomy with lead-time-to-replace, used downstream by the MRP
# reorder-point calculation. Lead times in months, calibrated against
# the candidate's field experience at Faena Candelaria.
ROLE_CATALOG: tuple[dict, ...] = (
    {"role": "Process Operator",       "criticality": "High",   "lead_time_months": 4},
    {"role": "Shift Supervisor",       "criticality": "Critical","lead_time_months": 7},
    {"role": "Maintenance Technician", "criticality": "High",   "lead_time_months": 5},
    {"role": "Process Engineer",       "criticality": "Critical","lead_time_months": 9},
    {"role": "Plant Manager",          "criticality": "Critical","lead_time_months": 14},
    {"role": "HSE Specialist",         "criticality": "High",   "lead_time_months": 6},
    {"role": "Logistics Coordinator",  "criticality": "Medium", "lead_time_months": 3},
    {"role": "Lab Technician",         "criticality": "Medium", "lead_time_months": 3},
    {"role": "HR Business Partner",    "criticality": "Medium", "lead_time_months": 4},
    {"role": "Finance Analyst",        "criticality": "Low",    "lead_time_months": 2},
    {"role": "Administrative Support", "criticality": "Low",    "lead_time_months": 1},
)


# ---------------------------------------------------------------------------
# Generator
# ---------------------------------------------------------------------------

@dataclass
class WorkforceDatasetGenerator:
    """
    Builds a per-employee snapshot table representing the *current state*
    of the global workforce, plus a label indicating whether each employee
    triggered a voluntary attrition event in the subsequent 12 months.

    Usage:
        gen = WorkforceDatasetGenerator(n_employees=8000, seed=42)
        df = gen.build()
        df.to_parquet("data/workforce.parquet", index=False)
    """

    n_employees: int = 8000
    seed: int = 42
    hubs: tuple[HubProfile, ...] = field(default_factory=lambda: HUBS)
    roles: tuple[dict, ...] = field(default_factory=lambda: ROLE_CATALOG)

    def __post_init__(self) -> None:
        # All randomness flows from this single Generator instance.
        # This is the same discipline applied at NotCo when rebuilding
        # MRP reports -- every number must be traceable to a known seed.
        self._rng = np.random.default_rng(self.seed)

    # -- public API -------------------------------------------------------

    def build(self) -> pd.DataFrame:
        """Compose the full dataset. Single entry point."""
        logger.info("Generating workforce dataset | n=%d | seed=%d", self.n_employees, self.seed)

        df = self._allocate_employees_to_hubs()
        df = self._assign_roles(df)
        df = self._assign_demographics(df)
        df = self._assign_operational_signals(df)
        df = self._assign_compensation(df)
        df = self._compute_attrition_label(df)

        logger.info(
            "Dataset built | rows=%d | global attrition rate=%.3f",
            len(df),
            df["voluntary_attrition_event"].mean(),
        )
        return df

    # -- stage 1: hubs ----------------------------------------------------

    def _allocate_employees_to_hubs(self) -> pd.DataFrame:
        """Allocate the total headcount across hubs respecting the
        headcount_share of each hub (sum normalized to 1.0)."""
        shares = np.array([h.headcount_share for h in self.hubs])
        shares = shares / shares.sum()
        counts = (shares * self.n_employees).astype(int)
        # Reconcile rounding so the total matches exactly.
        counts[0] += self.n_employees - counts.sum()

        rows = []
        emp_id = 100_000
        for hub, n in zip(self.hubs, counts):
            for _ in range(n):
                rows.append({
                    "employee_id": f"E{emp_id:06d}",
                    "hub_code": hub.code,
                    "country": hub.country,
                })
                emp_id += 1
        return pd.DataFrame(rows)

    # -- stage 2: roles ---------------------------------------------------

    def _assign_roles(self, df: pd.DataFrame) -> pd.DataFrame:
        """Assign role + criticality + lead time, weighted to respect
        each hub's critical_role_share."""
        role_records = []
        for hub_code, hub_df in df.groupby("hub_code"):
            hub = self._hub(hub_code)
            n = len(hub_df)
            critical_n = int(n * hub.critical_role_share)
            non_critical_n = n - critical_n

            critical_roles = [r for r in self.roles if r["criticality"] in ("Critical", "High")]
            non_critical_roles = [r for r in self.roles if r["criticality"] in ("Medium", "Low")]

            assigned = (
                self._rng.choice(critical_roles, size=critical_n).tolist()
                + self._rng.choice(non_critical_roles, size=non_critical_n).tolist()
            )
            self._rng.shuffle(assigned)
            for emp_id, role in zip(hub_df["employee_id"].tolist(), assigned):
                role_records.append({
                    "employee_id": emp_id,
                    "role": role["role"],
                    "role_criticality": role["criticality"],
                    "lead_time_months": role["lead_time_months"],
                })

        roles_df = pd.DataFrame(role_records)
        return df.merge(roles_df, on="employee_id", how="left")

    # -- stage 3: demographics & tenure ----------------------------------

    def _assign_demographics(self, df: pd.DataFrame) -> pd.DataFrame:
        """Age, tenure, gender, span of control. Tenure is drawn from a
        right-skewed distribution -- most employees are early-career,
        a long tail of veterans, which is realistic for industrial ops."""
        n = len(df)
        df = df.copy()

        df["age"] = np.clip(self._rng.normal(38, 9, n), 21, 65).round().astype(int)

        # Tenure in years, log-normal so long-tenure veterans exist but
        # the median sits around 4-5 years.
        df["tenure_years"] = np.clip(self._rng.lognormal(mean=1.4, sigma=0.7, size=n), 0.1, 35).round(1)

        df["gender"] = self._rng.choice(["F", "M", "X"], size=n, p=[0.32, 0.66, 0.02])

        # Span of control -- only supervisory roles have direct reports.
        is_supervisor = df["role"].isin(["Shift Supervisor", "Plant Manager", "HR Business Partner"])
        df["span_of_control"] = np.where(
            is_supervisor,
            self._rng.integers(3, 18, size=n),
            0,
        )

        # Performance rating 1-5, slightly elevated mean to mimic
        # the real-world rating inflation problem.
        df["performance_rating"] = np.clip(
            self._rng.normal(3.6, 0.7, n), 1.0, 5.0
        ).round(1)

        return df

    # -- stage 4: operational signals (overtime, engagement, commute) ----

    def _assign_operational_signals(self, df: pd.DataFrame) -> pd.DataFrame:
        """Inject the hub-specific operational pathologies. This is where
        the South Africa overtime/engagement bias enters the data."""
        df = df.copy()
        overtime = np.zeros(len(df))
        engagement = np.zeros(len(df))
        commute = np.zeros(len(df))

        for hub_code, group_idx in df.groupby("hub_code").groups.items():
            hub = self._hub(hub_code)
            idx = np.asarray(group_idx)
            n_h = len(idx)

            overtime[idx] = np.clip(
                self._rng.normal(hub.overtime_mean_hours, hub.overtime_std, n_h),
                0, 120,
            )
            engagement[idx] = np.clip(
                self._rng.normal(hub.engagement_mean, hub.engagement_std, n_h),
                1.0, 5.0,
            )
            commute[idx] = np.clip(
                self._rng.normal(hub.commute_km_mean, hub.commute_km_mean * 0.4, n_h),
                0.5, 200,
            )

        df["overtime_hours_monthly"] = overtime.round(1)
        df["engagement_score"] = engagement.round(2)
        df["commute_km"] = commute.round(1)

        # Absenteeism days last 12m -- positively correlated with overtime,
        # negatively with engagement. Industrial reality: tired, disengaged
        # people miss more shifts.
        absent_signal = (
            0.06 * df["overtime_hours_monthly"]
            - 1.2 * df["engagement_score"]
            + self._rng.normal(0, 1.5, len(df))
            + 6.0
        )
        df["absent_days_12m"] = np.clip(absent_signal, 0, 60).round().astype(int)

        # Certification expiry -- critical roles require periodic
        # recertification. Months until expiry; <3 is a risk flag.
        df["months_to_cert_expiry"] = np.where(
            df["role_criticality"].isin(["Critical", "High"]),
            self._rng.integers(0, 36, size=len(df)),
            -1,  # not applicable
        )

        return df

    # -- stage 5: compensation -------------------------------------------

    def _assign_compensation(self, df: pd.DataFrame) -> pd.DataFrame:
        """Salary band derived from role, tenure, hub. Internal pay
        equity ratio = employee salary / role-hub median. <0.9 flags
        an equity gap, a known attrition driver."""
        df = df.copy()

        role_base = {
            "Process Operator": 38_000, "Shift Supervisor": 62_000,
            "Maintenance Technician": 45_000, "Process Engineer": 78_000,
            "Plant Manager": 140_000, "HSE Specialist": 58_000,
            "Logistics Coordinator": 44_000, "Lab Technician": 36_000,
            "HR Business Partner": 70_000, "Finance Analyst": 55_000,
            "Administrative Support": 28_000,
        }
        df["role_base_salary_usd"] = df["role"].map(role_base)

        # Effective salary = role base * hub salary index * (1 + tenure premium)
        # * gaussian noise -- this noise is the variable internal equity gaps
        # live inside.
        hub_idx = df["hub_code"].map({h.code: h.salary_index for h in self.hubs})
        tenure_premium = np.clip(0.02 * df["tenure_years"], 0, 0.45)
        noise = self._rng.normal(1.0, 0.07, len(df))
        df["salary_usd"] = (
            df["role_base_salary_usd"] * hub_idx * (1 + tenure_premium) * noise
        ).round(0)

        # Pay equity ratio against role-hub median (built from the data
        # we just generated -- the analyst's view, not a god's-eye view).
        med = df.groupby(["role", "hub_code"])["salary_usd"].transform("median")
        df["pay_equity_ratio"] = (df["salary_usd"] / med).round(3)

        return df

    # -- stage 6: ATTRITION LABEL ---------------------------------------

    def _compute_attrition_label(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Compose a latent attrition propensity from the operational signals,
        then sample the binary event. This is the *ground truth* the
        downstream ML model has to recover.

        The signal structure is intentional and documented so that the
        ML feature importance is interpretable and defensible to leaders:

          + overtime_hours_monthly      (burnout)
          + commute_km                  (life friction)
          + months_to_cert_expiry near 0 (career stall on critical roles)
          + (pay_equity_ratio < 0.9)    (internal inequity)
          - engagement_score            (cultural anchor)
          - tenure_years (concave)      (early-career flight risk)
          + hub.base_attrition          (macro market)
        """
        df = df.copy()

        hub_base = df["hub_code"].map({h.code: h.base_attrition for h in self.hubs})

        # Linear scoring function -- coefficients are tuned so the overall
        # attrition rate sits around 14-16%, matching industrial benchmarks.
        # Intercept calibrated empirically against the bundled seed.
        score = (
            -0.9
            + 0.030 * df["overtime_hours_monthly"]
            + 0.012 * df["commute_km"]
            - 0.65  * df["engagement_score"]
            - 0.10  * np.sqrt(df["tenure_years"])    # concave protective effect
            + 1.05  * (df["pay_equity_ratio"] < 0.90).astype(int)
            + 0.55  * ((df["months_to_cert_expiry"] >= 0) & (df["months_to_cert_expiry"] < 3)).astype(int)
            + 4.0   * hub_base                       # macro hub effect
        )

        # Logistic transform -> probability -> Bernoulli draw.
        prob = 1.0 / (1.0 + np.exp(-score))
        df["attrition_probability_latent"] = prob.round(4)
        df["voluntary_attrition_event"] = (self._rng.random(len(df)) < prob).astype(int)

        return df

    # -- helpers ---------------------------------------------------------

    def _hub(self, code: str) -> HubProfile:
        for h in self.hubs:
            if h.code == code:
                return h
        raise KeyError(f"Unknown hub: {code}")


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Generate synthetic global workforce dataset.")
    p.add_argument("--employees", type=int, default=8000, help="Total number of FTEs to simulate.")
    p.add_argument("--seed", type=int, default=42, help="Master random seed.")
    p.add_argument("--output", type=Path, default=Path("data/workforce.parquet"),
                   help="Output path (.parquet or .csv).")
    return p.parse_args()


def main() -> None:
    args = _parse_args()
    gen = WorkforceDatasetGenerator(n_employees=args.employees, seed=args.seed)
    df = gen.build()

    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.output.suffix == ".csv":
        df.to_csv(args.output, index=False)
    else:
        df.to_parquet(args.output, index=False)
    logger.info("Wrote %d rows to %s", len(df), args.output)


if __name__ == "__main__":
    main()
