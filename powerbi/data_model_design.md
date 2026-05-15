# Power BI Data Model Design

> **Model**: Star schema with one accumulating-snapshot fact, three event-stream facts, and seven conformed dimensions. Optimized for executive-grade query latency (P95 < 1.5s) on a Databricks Direct Lake semantic model.

---

## 1. Why star, not snowflake

A snowflake is mathematically purer but Power BI's VertiPaq engine **rewards denormalization** of low-cardinality conformed dimensions. The two extra hops in a snowflake cost more in scan time than they save in storage, especially on Direct Lake where storage is parquet-compressed already.

The decision rule used here:
- Dimensions ≤ 10k rows → flatten (star).
- Dimensions > 10k rows AND with their own slowly-changing attributes → keep separate (becomes a degenerate snowflake on those few branches).

In this model only the `dim_employee` table crosses the threshold, but even there we flatten because employee count is bounded at ~10k and the model is *not* surfacing individual rows to end users — only aggregations.

---

## 2. Schema diagram (logical)

```
                          ┌────────────────────┐
                          │   dim_date         │  (calendar, fiscal, ISO week)
                          └─────────┬──────────┘
                                    │
            ┌───────────────────────┼────────────────────────┐
            │                       │                        │
┌───────────▼─────────┐  ┌──────────▼──────────┐  ┌──────────▼──────────┐
│ fact_headcount_     │  │ fact_attrition_     │  │ fact_workforce_     │
│ snapshot_monthly    │  │ event               │  │ gap_projection      │
│ (accumulating)      │  │ (event stream)      │  │ (ML output)         │
└──────┬──────────────┘  └──────┬──────────────┘  └──────┬──────────────┘
       │                        │                        │
       │              ┌─────────┴─────────────┐          │
       │              │                       │          │
       │   ┌──────────▼─────────┐  ┌──────────▼──────────▼──┐
       └──►│ dim_employee       │  │ dim_role               │
           │ (SCD Type 2)       │  │ (criticality, lead_t)  │
           └──────┬─────────────┘  └────────┬───────────────┘
                  │                         │
                  │           ┌─────────────┘
                  │           │
        ┌─────────▼───────────▼─────────┐
        │ dim_hub                       │
        │ (country, timezone, currency) │
        └───────────────────────────────┘

        Other dims attached to facts where relevant:
            dim_attrition_reason     -> fact_attrition_event
            dim_role_family          -> dim_role (degenerate branch)
            dim_organization_unit    -> fact_headcount_snapshot_monthly
```

---

## 3. Fact tables

### 3.1 `fact_headcount_snapshot_monthly` (accumulating snapshot)

| Column | Type | Notes |
|---|---|---|
| `snapshot_date_key` | int | FK → dim_date |
| `employee_key` | int | FK → dim_employee (SCD2 surrogate) |
| `hub_key` | int | FK → dim_hub |
| `role_key` | int | FK → dim_role |
| `org_unit_key` | int | FK → dim_organization_unit |
| `is_active_flag` | int | 1 / 0 |
| `tenure_days` | int | computed at snapshot |
| `overtime_hours_month` | decimal(8,2) | |
| `absent_days_month` | int | |
| `engagement_score` | decimal(3,2) | |
| `salary_usd_monthly` | decimal(12,2) | role × hub × tenure aggregation only — view filters n<10 |
| `headcount_unit` | int | always 1 — additive across all dims |

**Grain**: one row per employee per month-end. ~96,000 rows/year at 8,000 FTE.

**Why monthly**: aligns with payroll close and the S&OP planning rhythm. Daily would be 30× the rows and the visualizations all roll up to month anyway.

### 3.2 `fact_attrition_event` (event stream)

| Column | Type | Notes |
|---|---|---|
| `event_date_key` | int | FK → dim_date |
| `employee_key` | int | FK → dim_employee |
| `hub_key`, `role_key`, `org_unit_key` | int | FK |
| `attrition_reason_key` | int | FK → dim_attrition_reason |
| `is_voluntary_flag` | int | the key target measure |
| `tenure_days_at_event` | int | |
| `last_engagement_score` | decimal(3,2) | |
| `last_overtime_hours_3m_avg` | decimal(8,2) | |
| `event_count` | int | always 1 — additive |

**Grain**: one row per termination event.

### 3.3 `fact_workforce_gap_projection` (ML output)

| Column | Type | Notes |
|---|---|---|
| `forecast_date_key` | int | FK → dim_date (the as-of date of the forecast) |
| `target_date_key` | int | FK → dim_date (the horizon being projected) |
| `hub_key`, `role_key` | int | FK |
| `current_headcount` | int | |
| `expected_attrition_count` | decimal(10,2) | from sum of predicted probabilities |
| `pipeline_arrivals_count` | int | from recruitment Power Apps surface |
| `demanded_headcount` | int | from operational plan |
| `safety_stock_target` | int | bench target |
| `projected_gap` | decimal(10,2) | computed measure |
| `lead_time_months` | int | from dim_role |
| `risk_class` | string | `On Track` / `At Risk` / `Critical Stockout` |

**Grain**: one row per (forecast_date × target_date × hub × role).

---

## 4. Dimensions

### 4.1 `dim_date` (standard calendar)
Marked as the model's date table. Includes ISO week, fiscal periods aligned to the corporate calendar, and a `is_workday_by_hub` boolean (different hubs have different public holidays).

### 4.2 `dim_employee` (SCD Type 2)
Carries the slowly-changing attributes the analytics team needs to see *as they were at the time of measurement*: role, hub, organizational unit, manager linkage. Anonymized surrogate key, never the human-readable employee id, in any Power BI artifact. The natural-key resolution stays in Databricks Unity Catalog with restricted grants.

### 4.3 `dim_hub`
Static, four rows: CL, GR, IN, ZA. Carries country, timezone, currency, ISO-3166 code, regulatory regime (`GDPR` / `Ley 19.628` / `DPDP` / `POPIA`) — the last one is what powers the **row-level security rules** in the published dataset.

### 4.4 `dim_role`
~25 rows including a `role_family` degenerate branch, `criticality` (Critical/High/Medium/Low), `lead_time_months` (drives the MRP reorder-point measure).

### 4.5 `dim_attrition_reason`
~15 standardized exit reason codes mapped from raw HRIS values via a Silver-layer cleansing rule. Includes a `is_regrettable_flag` for the regrettable-attrition KPIs.

### 4.6 `dim_organization_unit`
Hierarchy: Business Unit → Function → Department. Parent-child path stored as a string for DAX `PATHCONTAINS` filtering.

---

## 5. Storage mode & refresh

- **Direct Lake** on the underlying Delta tables in `wfp_gold` (Databricks).
- Gold tables are refreshed by the Databricks pipeline at 04:00 in each hub's timezone (four refresh batches per day).
- The Power BI semantic model is on **automatic page refresh** at 15-minute intervals for executive dashboards; HRBP dashboards are on user-initiated refresh.
- ML output table is refreshed monthly (the attrition model is re-trained on the 1st of each month — see `.github/workflows/model-retrain.yml`).

---

## 6. Row-level security (RLS)

Two roles in the published dataset:

| RLS role | Filter applied to `dim_hub` | Audience |
|---|---|---|
| `RLS_Global_HR` | (none) | VP People, central People Analytics team |
| `RLS_Hub_HRBP_<code>` | `[hub_code] = "<code>"` | HRBPs for that specific hub |

User-to-role assignment is managed in an Azure AD security group and propagated to the Power BI workspace, so leavers and movers do not require manual ticket work.

Compensation visuals are additionally hidden behind **object-level security**: only the `RLS_Comp_Approved` AAD group sees those pages. Everyone else gets a friendly "Visual hidden by policy" placeholder.

---

## 7. Performance budget

| Visual class | Target P95 | Mitigation if violated |
|---|---|---|
| Executive landing page | 1.5 s | Pre-aggregated table on warehouse, materialized at refresh |
| HRBP drill-down | 3.0 s | DAX measure caching, replace nested CALCULATE with variables |
| ML gap projection page | 2.5 s | Pre-computed in the Gold table, not in DAX |
| Self-service Q&A | 4.0 s | Bounded by VertiPaq cold-cache state |
