# Implementation Guide

> From this portfolio repository to a working deployment in production. Twelve weeks, six milestones, one team.

This is the path the candidate would walk on day one, after the offer is signed. It assumes the target organization has Azure, Databricks (Premium or above), Microsoft 365 with Power BI Premium and Copilot Studio licenses, and an existing HRIS.

---

## 1. Pre-flight — week 0

Before touching infrastructure, get these three artifacts agreed in writing:

| Artifact | Owner | Why it must precede code |
|---|---|---|
| **Role taxonomy & criticality map** | Head of HR Operations | Without it, the MRP gap projection has nothing to net against. Cannot be reverse-engineered from HRIS data. |
| **Lead-time-to-hire by role family** | Talent Acquisition lead | Drives the reorder-point math. Without it, every projection is a guess. |
| **Operational plan (S&OP) FTE demand signal** | Operations Planning | This is the `D(r,h,t)` in the workforce inventory equation. If Operations does not own a forward FTE plan, that is the *first* problem to solve, before the analytics. |

The candidate has lived this sequence at NotCo. The single biggest cause of failed analytics deployments in industrial settings is starting with the model instead of these three artifacts.

---

## 2. Milestone 1 — Foundation (weeks 1–2)

### 2.1 Provision
- Databricks workspace in the primary hub region (Chile-Central if available, otherwise the closest geo).
- ADLS Gen2 storage accounts: one *raw* container per source system, one *curated* container.
- Unity Catalog enabled. Three schemas: `wfp_bronze`, `wfp_silver`, `wfp_gold`.
- Azure AD security groups: `aad-wfp-engineers`, `aad-wfp-analysts`, `aad-wfp-agent-users`, plus per-hub `aad-wfp-hrbp-cl|gr|in|za`.

### 2.2 Repository
- Fork this repository into the target organization.
- Configure branch protection on `main`: required PR review (2 approvers), required CI status checks, no force push.
- Add repository secrets: `DATABRICKS_HOST`, `DATABRICKS_TOKEN`, `DATABRICKS_RETRAIN_JOB_ID`, `SLACK_WEBHOOK_URL`.

### 2.3 Acceptance criteria
- CI green on the first PR (lint / type-check / test / smoke pipeline).
- A developer can run `python -m src.data_pipeline.synthetic_data_generator --employees 8000 --output data/workforce.parquet` against the empty workspace and get the expected artifact.

---

## 3. Milestone 2 — Bronze + Silver layer (weeks 3–4)

### 3.1 Ingestion
- Build Auto Loader streams from the four sources (HRIS, T&A, ATS, Engagement Survey) into `wfp_bronze`. Use Delta Live Tables for schema evolution.
- Pin `wfp_bronze` retention to 24 months. Bronze is append-only — no deletions, no in-place updates.

### 3.2 Conformance
- Build Silver-layer transformations:
  - `wfp_silver.dim_employee` — SCD Type 2 on (`role`, `hub`, `org_unit`).
  - `wfp_silver.workforce_current_snapshot` — monthly accumulating snapshot, the input the ML notebook expects.
  - Standardize the role taxonomy against the catalogue agreed in pre-flight.
- Apply DLT expectations: every Silver table has at least one assertion (e.g. `employee_id IS NOT NULL`, `hub_code IN ('CL','GR','IN','ZA')`).

### 3.3 Acceptance criteria
- Daily refresh runs green for 7 consecutive days.
- A spot-check reconciliation against the HRIS aggregate headcount is within 0.5%.

---

## 4. Milestone 3 — ML pipeline + Gold semantic layer (weeks 5–7)

### 4.1 Deploy the ML code as-is
- The classes in `src/ml_models/` need no modification. They run on Databricks Runtime 14.3 LTS unchanged.
- Notebook `notebooks/03_attrition_model_training.py` is the orchestration entry-point. Wire it as a Databricks Workflow with monthly cron (matches `model-retrain.yml`).
- Configure MLflow Experiment: `/People Analytics/AttritionClassifier`.

### 4.2 Gold semantic views
- Apply `sql/gold_workforce_kpis.sql` against the SQL Warehouse.
- Grant `SELECT` on every `vw_*` view to the service principal `sp-wfp-agent` only. No grants on Silver or Bronze.

### 4.3 Calibration the first time
- The hub-bias coefficients in the synthetic generator are *not* used in production — real data replaces them.
- Re-run the model. Confirm ROC-AUC ≥ 0.65 on hold-out (the floor at which the platform is operationally useful).
- If ROC-AUC < 0.65 against real data, the feature set needs enrichment, **not** the algorithm. Add manager-tenure-in-role, span-of-control depth, internal-mobility flags. The candidate has run this exact debugging loop at NotCo against SAP MRP signal quality.

### 4.4 Acceptance criteria
- Model in MLflow with ROC-AUC ≥ 0.65, registered to `Production` stage.
- `fact_workforce_gap_projection` populated end-to-end against real headcount.

---

## 5. Milestone 4 — Power BI semantic layer (weeks 7–8, parallel to ML)

- Build the model per `powerbi/data_model_design.md`. Direct Lake mode, not import.
- Copy the DAX measures from `powerbi/dax_measures.dax` into the model verbatim.
- Configure RLS roles per the design doc. Configure object-level security on compensation visuals.
- Three report pages, no more:
  1. **Executive landing** — Service Level Critical Roles, Voluntary Attrition Rate L12M, Projected Workforce Gap %.
  2. **HRBP drill-down** — by hub, role family, tenure band; filtered by `RLS_Hub_HRBP_<code>`.
  3. **Workforce Planning** — 1- to 12-month horizon gap projection, reorder-point flag, recommended hire dates.

Resist the temptation to add a fourth page. Every additional page dilutes the executive conversation.

---

## 6. Milestone 5 — AI agent (weeks 8–10)

### 6.1 Power Automate flow
- Build per `src/agent/power_automate_flow.md`. Five HTTP actions, one per KPI view.
- Test each KPI in isolation in the Power Automate test pane before connecting to Copilot.
- Add the audit-log Azure Monitor connection. Verify a query produces an audit record.

### 6.2 Copilot Studio agent
- Paste the system prompt from `src/agent/system_prompt.md` verbatim. Do not paraphrase — every line is doing work.
- Wire the five flow actions as tools.
- Run the seven test cases from `system_prompt.md §4` in the Copilot Studio test pane. All seven must pass before any user is given access.

### 6.3 Publish to Teams
- Initially as a private channel with the People Analytics team and 2-3 friendly HRBP pilots.
- Two-week observation period: review every audit-log entry, every refusal, every unusual query.

### 6.4 Acceptance criteria
- Seven test cases pass.
- Zero individual-level data points in any audit-log entry over the 2-week pilot.
- 90% of pilot user questions resolved without escalation to a human analyst.

---

## 7. Milestone 6 — Rollout + retention workflow (weeks 11–12)

- Open the agent to all hubs progressively (Chile first, then Greece, India, South Africa over 3 weeks).
- Deploy the Power Apps retention workflow: HRBP receives a Teams adaptive card for every employee scored in the top decile, with the 90-day playbook as a checklist.
- Establish the monthly review rhythm: People Analytics presents Service Level on Critical Roles to the COO and VP People in the same meeting where Operations presents production fill rate. **Same room, same cadence, same KPI shape** — this is the cultural lever that makes the platform stick.

---

## 8. What happens in week 13

The platform is live. The candidate's job moves to the loop that keeps it useful:

| Cadence | Activity |
|---|---|
| Weekly | Drift-check the model's calibration on the latest weekly cohort. Investigate any feature whose importance has shifted >10pp. |
| Monthly | Re-train (automated). Review the diff in MLflow against the prior version. Promote only if the gate in `model-retrain.yml` passes. |
| Quarterly | Re-estimate the financial impact against actuals. The pessimistic / base / optimistic ranges from `docs/financial-impact.md` collapse to a single line. |
| Annually | Re-validate the role taxonomy and lead-time map. Operations evolves; the taxonomy must evolve with it. |

---

## 9. Anti-patterns the candidate will refuse

These are not theoretical. Each has been seen in the field, including at NotCo:

1. **"Can we add the salary column to the Copilot agent for the VP?"** — No. The governance perimeter is non-negotiable. The VP can request the report from People Analytics through the normal channel.
2. **"Can we ship without the role taxonomy agreement because we are blocked?"** — No. Shipping without it builds the wrong incentives into the model and creates technical debt that cannot be retired later.
3. **"Can we use the model's predicted probability as a performance indicator for individuals?"** — No. The probability is a planning input, not a personnel signal. This is the single fastest way to destroy organizational trust in the platform.
4. **"Can we skip the audit log to ship faster?"** — No. The audit log is the operational evidence in a future regulator conversation. Cutting it now costs more than it saves.

---

*The framework is most valuable not in the first month, but in month 13, when "Service Level on Critical Roles" sits next to "Production Fill Rate" on the COO's dashboard, and Operations and HR are arguing over the same number for the first time.*
