-- ============================================================================
-- Gold-layer semantic views — wfp_gold schema (Databricks SQL Warehouse)
-- ============================================================================
--
-- These views are the ONLY surface exposed downstream:
--    * Copilot Studio agent (via Power Automate)
--    * Power BI Direct Lake semantic model
--    * Power Apps retention workflow
--
-- Two non-negotiable contracts enforced at this layer:
--    1. k-anonymity floor: every aggregate slice has n_employees >= 10.
--       Slices below the floor are filtered out at the view, before any
--       consumer sees them.
--    2. No PII column ever appears in these views. employee_key is a
--       surrogate; the natural identifier never leaves Silver.
--
-- Defence in depth: the same k>=10 rule is also enforced in the Copilot
-- Studio system prompt and again in the Power Automate input validator.
-- A failure at any one layer is contained by the next two.
--
-- Optimization mindset: every view is filtered + grouped at the source,
-- so VertiPaq / SQL Warehouse cache only ever has to scan the minimum
-- necessary rows. The same discipline applied to NotCo's SAP MRP
-- analytical views -- never push 30M rows downstream to do work that
-- belongs at the source.
-- ============================================================================


USE CATALOG main;
USE SCHEMA  wfp_gold;


-- ----------------------------------------------------------------------------
-- 1. Rolling headcount by hub × role family (last 3 month-ends)
-- ----------------------------------------------------------------------------
CREATE OR REPLACE VIEW vw_headcount_rolling AS
WITH last_three_snapshots AS (
    SELECT DISTINCT snapshot_date
    FROM   fact_headcount_snapshot_monthly
    ORDER  BY snapshot_date DESC
    LIMIT  3
),
agg AS (
    SELECT
        h.hub_code,
        h.country,
        r.role_family,
        r.criticality              AS role_criticality,
        f.snapshot_date,
        COUNT(*)                   AS n_employees,
        AVG(f.tenure_days / 365.0) AS avg_tenure_years,
        AVG(f.overtime_hours_month) AS avg_overtime_hours,
        AVG(f.engagement_score)     AS avg_engagement_score
    FROM   fact_headcount_snapshot_monthly f
        JOIN dim_hub  h ON f.hub_key  = h.hub_key
        JOIN dim_role r ON f.role_key = r.role_key
    WHERE  f.is_active_flag = 1
      AND  f.snapshot_date IN (SELECT snapshot_date FROM last_three_snapshots)
    GROUP  BY h.hub_code, h.country, r.role_family, r.criticality, f.snapshot_date
)
SELECT *
FROM   agg
WHERE  n_employees >= 10;          -- k-anonymity floor


-- ----------------------------------------------------------------------------
-- 2. Voluntary attrition rate by hub × role family × tenure band (L12M)
-- ----------------------------------------------------------------------------
CREATE OR REPLACE VIEW vw_attrition_rate AS
WITH window_bounds AS (
    SELECT
        MAX(event_date)                        AS as_of_date,
        ADD_MONTHS(MAX(event_date), -11)       AS window_start
    FROM fact_attrition_event
),
exits AS (
    SELECT
        h.hub_code,
        h.country,
        r.role_family,
        CASE
            WHEN e.tenure_days_at_event <  365   THEN '0-1y'
            WHEN e.tenure_days_at_event <  1095  THEN '1-3y'
            WHEN e.tenure_days_at_event <  2555  THEN '3-7y'
            WHEN e.tenure_days_at_event < 5475   THEN '7-15y'
            ELSE '15y+'
        END                                       AS tenure_band,
        COUNT(*)                                  AS voluntary_exits
    FROM   fact_attrition_event e
        JOIN dim_hub  h ON e.hub_key  = h.hub_key
        JOIN dim_role r ON e.role_key = r.role_key
        JOIN window_bounds w ON e.event_date BETWEEN w.window_start AND w.as_of_date
    WHERE  e.event_type        = 'EXIT'
      AND  e.is_voluntary_flag = 1
    GROUP  BY h.hub_code, h.country, r.role_family, tenure_band
),
hc_window AS (
    SELECT
        h.hub_code,
        r.role_family,
        CASE
            WHEN f.tenure_days <  365   THEN '0-1y'
            WHEN f.tenure_days <  1095  THEN '1-3y'
            WHEN f.tenure_days <  2555  THEN '3-7y'
            WHEN f.tenure_days <  5475  THEN '7-15y'
            ELSE '15y+'
        END                                AS tenure_band,
        AVG(CASE WHEN f.is_active_flag = 1 THEN 1.0 ELSE 0.0 END)
            * COUNT(DISTINCT f.employee_key) AS avg_active_hc
    FROM   fact_headcount_snapshot_monthly f
        JOIN dim_hub  h ON f.hub_key  = h.hub_key
        JOIN dim_role r ON f.role_key = r.role_key
        JOIN window_bounds w
            ON f.snapshot_date BETWEEN w.window_start AND w.as_of_date
    GROUP  BY h.hub_code, r.role_family, tenure_band
)
SELECT
    e.hub_code,
    e.country,
    e.role_family,
    e.tenure_band,
    e.voluntary_exits,
    CAST(hc.avg_active_hc AS INT) AS n_employees,
    ROUND(e.voluntary_exits / NULLIF(hc.avg_active_hc, 0), 4)
                                  AS attrition_rate_l12m,
    (SELECT as_of_date FROM window_bounds) AS as_of_date
FROM   exits e
    JOIN hc_window hc
        ON  e.hub_code    = hc.hub_code
        AND e.role_family = hc.role_family
        AND e.tenure_band = hc.tenure_band
WHERE  hc.avg_active_hc >= 10;     -- k-anonymity floor


-- ----------------------------------------------------------------------------
-- 3. Workforce gap projection (MRP-style) — the headline ML-driven view
-- ----------------------------------------------------------------------------
-- This view IS the workforce inventory equation:
--   G(r,h,t) = D(r,h,t) + S(r,h) - [H(r,h,t) - A_pred(r,h,t) + P(r,h,t)]
--
-- Positive gap at horizon t means a planned stockout. The view also
-- emits a risk_class label that drives the colour scale on the executive
-- dashboard and the alerts that Power Automate routes to HRBPs.
-- ----------------------------------------------------------------------------
CREATE OR REPLACE VIEW vw_workforce_gap AS
WITH base AS (
    SELECT
        p.forecast_date,
        p.target_date,
        h.hub_code,
        h.country,
        r.role_family,
        r.criticality                                AS role_criticality,
        r.lead_time_months,
        SUM(p.current_headcount)                     AS current_headcount,
        SUM(p.expected_attrition_count)              AS expected_attrition_count,
        SUM(p.pipeline_arrivals_count)               AS pipeline_arrivals_count,
        SUM(p.demanded_headcount)                    AS demanded_headcount,
        SUM(p.safety_stock_target)                   AS safety_stock_target
    FROM   fact_workforce_gap_projection p
        JOIN dim_hub  h ON p.hub_key  = h.hub_key
        JOIN dim_role r ON p.role_key = r.role_key
    GROUP  BY p.forecast_date, p.target_date, h.hub_code, h.country,
             r.role_family, r.criticality, r.lead_time_months
),
scored AS (
    SELECT
        b.*,
        b.demanded_headcount
            + b.safety_stock_target
            - (b.current_headcount - b.expected_attrition_count + b.pipeline_arrivals_count)
                                                     AS projected_gap,
        MONTHS_BETWEEN(b.target_date, b.forecast_date)
                                                     AS months_to_horizon
    FROM   base b
)
SELECT
    s.*,
    CASE
        WHEN s.projected_gap <= 0                                          THEN 'On Track'
        WHEN s.projected_gap > 0 AND s.months_to_horizon > s.lead_time_months THEN 'At Risk'
        ELSE 'Critical Stockout'   -- inside lead time, cannot solve reactively
    END                                              AS risk_class,
    s.current_headcount                              AS n_employees      -- for k filter
FROM   scored s
WHERE  s.current_headcount >= 10;  -- k-anonymity floor


-- ----------------------------------------------------------------------------
-- 4. Absenteeism rate by hub × role family
-- ----------------------------------------------------------------------------
CREATE OR REPLACE VIEW vw_absenteeism AS
SELECT
    h.hub_code,
    h.country,
    r.role_family,
    DATE_TRUNC('MONTH', f.snapshot_date)   AS snapshot_month,
    SUM(f.absent_days_month)                AS total_absent_days,
    SUM(f.scheduled_workdays_month)         AS total_scheduled_days,
    ROUND(SUM(f.absent_days_month) / NULLIF(SUM(f.scheduled_workdays_month), 0), 4)
                                            AS absenteeism_rate,
    COUNT(DISTINCT f.employee_key)          AS n_employees
FROM   fact_headcount_snapshot_monthly f
    JOIN dim_hub  h ON f.hub_key  = h.hub_key
    JOIN dim_role r ON f.role_key = r.role_key
WHERE  f.is_active_flag = 1
GROUP  BY h.hub_code, h.country, r.role_family,
         DATE_TRUNC('MONTH', f.snapshot_date)
HAVING COUNT(DISTINCT f.employee_key) >= 10;


-- ----------------------------------------------------------------------------
-- 5. Operational Burnout Index — distribution percentiles (never individuals)
-- ----------------------------------------------------------------------------
-- The agent and dashboards expose the *distribution* of OBI, never an
-- individual value. This is the GDPR / POPIA-compliant way to talk
-- about burnout: a story about the slice, not the person.
-- ----------------------------------------------------------------------------
CREATE OR REPLACE VIEW vw_burnout_index_pctiles AS
WITH latest_snapshot AS (
    SELECT MAX(snapshot_date) AS as_of_date
    FROM   fact_headcount_snapshot_monthly
),
obi AS (
    SELECT
        h.hub_code,
        r.role_family,
        f.overtime_hours_month / GREATEST(f.engagement_score, 0.5) AS obi
    FROM   fact_headcount_snapshot_monthly f
        JOIN dim_hub  h ON f.hub_key  = h.hub_key
        JOIN dim_role r ON f.role_key = r.role_key
        JOIN latest_snapshot l ON f.snapshot_date = l.as_of_date
    WHERE  f.is_active_flag = 1
)
SELECT
    hub_code,
    role_family,
    COUNT(*)                                        AS n_employees,
    PERCENTILE_APPROX(obi, 0.50)                    AS obi_p50,
    PERCENTILE_APPROX(obi, 0.75)                    AS obi_p75,
    PERCENTILE_APPROX(obi, 0.90)                    AS obi_p90,
    (SELECT as_of_date FROM latest_snapshot)        AS as_of_date
FROM   obi
GROUP  BY hub_code, role_family
HAVING COUNT(*) >= 10;


-- ----------------------------------------------------------------------------
-- 6. Service level on critical roles -- the single executive number
-- ----------------------------------------------------------------------------
CREATE OR REPLACE VIEW vw_service_level_critical AS
SELECT
    forecast_date,
    target_date,
    hub_code,
    country,
    SUM(demanded_headcount)                                 AS total_demand,
    SUM(GREATEST(projected_gap, 0))                         AS total_unfilled,
    ROUND(
        1 - SUM(GREATEST(projected_gap, 0))
            / NULLIF(SUM(demanded_headcount), 0),
        4
    )                                                       AS service_level
FROM   vw_workforce_gap
WHERE  role_criticality = 'Critical'
GROUP  BY forecast_date, target_date, hub_code, country;


-- ============================================================================
-- Grants (executed by a separate migration; included here as documentation).
-- ============================================================================
-- GRANT SELECT ON VIEW wfp_gold.vw_headcount_rolling       TO `sp-wfp-agent`;
-- GRANT SELECT ON VIEW wfp_gold.vw_attrition_rate          TO `sp-wfp-agent`;
-- GRANT SELECT ON VIEW wfp_gold.vw_workforce_gap           TO `sp-wfp-agent`;
-- GRANT SELECT ON VIEW wfp_gold.vw_absenteeism             TO `sp-wfp-agent`;
-- GRANT SELECT ON VIEW wfp_gold.vw_burnout_index_pctiles   TO `sp-wfp-agent`;
-- GRANT SELECT ON VIEW wfp_gold.vw_service_level_critical  TO `sp-wfp-agent`;
--
-- The service principal `sp-wfp-agent` has NO grants on any other schema.
-- This is the database-level layer of the defence-in-depth governance.
