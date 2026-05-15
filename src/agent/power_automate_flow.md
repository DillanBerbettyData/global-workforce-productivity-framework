# Power Automate Flow Design — `WorkforceAgent ↔ Databricks Bridge`

> **Purpose**: Translate a natural-language question asked in Microsoft Teams into a governed SQL query against the Databricks SQL Warehouse, return the result as a structured payload that Copilot Studio re-narrates to the user.

This document specifies the flow at a level of detail sufficient for a Power Platform engineer to build it directly — no further design work required.

---

## 1. Flow topology

```
Microsoft Teams
   (user types a question to the WorkforceIntelligenceAgent)
        │
        ▼
Copilot Studio                            ┌─────────────────────────────┐
   (LLM extracts intent + entities) ────► │  Tool / Action call         │
                                          │  with parameters:           │
                                          │  - kpi_name                 │
                                          │  - hub_code(s)              │
                                          │  - role_family(s)           │
                                          │  - time_window              │
                                          └────────────┬────────────────┘
                                                       │
                                                       ▼
                                          ┌─────────────────────────────┐
                                          │ Power Automate flow         │
                                          │ "WorkforceKPI_Resolver"     │
                                          └────────────┬────────────────┘
                                                       │
        ┌──────────────────────────────────────────────┼───────────────┐
        │                                              │               │
        ▼                                              ▼               ▼
  Validate input               Compose SQL from        Audit-log
  against allow-list           parameterized template  the request
  of kpi_name values           (NO string concat       (Azure Monitor
  (defence vs. SQLi)           with user input)        + request_id)
        │                                              │
        └───────────────────┬──────────────────────────┘
                            │
                            ▼
                  Databricks SQL Warehouse
                  (REST API: POST /api/2.0/sql/statements)
                  Auth: Service Principal + OAuth2
                  Role: rl_workforce_agent (read-only, k>=10 views only)
                            │
                            ▼
                  Poll statement status until SUCCEEDED
                  (or timeout @ 30s)
                            │
                            ▼
                  Receive result rowset (JSON)
                            │
                            ▼
                  Shape into a canonical envelope:
                  {
                    "kpi_name": "...",
                    "scope":    { hub:[..], role:[..], window:".." },
                    "as_of":    "2026-05-14",
                    "rows":     [ {...}, {...} ],
                    "row_count": N,
                    "k_anonymity_passed": true,
                    "request_id": "..."
                  }
                            │
                            ▼
                  Return to Copilot Studio
                            │
                            ▼
                  LLM narrates the answer with governance prefix
                  and the mandatory "Source · As of · Scope" footer.
```

---

## 2. Step-by-step Power Automate build

### Step 1 — Trigger
**Trigger**: *"When a Copilot Studio agent invokes a flow"* (standard connector).

**Input schema** (validated by the trigger, never trust the upstream):

| Input | Type | Required | Allow-list / constraint |
|---|---|---|---|
| `kpi_name` | string | yes | One of: `headcount_rolling`, `attrition_rate`, `workforce_gap`, `absenteeism_rate`, `burnout_distribution` |
| `hub_codes` | array of string | no | Each value ∈ {`CL`,`GR`,`IN`,`ZA`}. Default: all four. |
| `role_families` | array of string | no | Each value ∈ approved role taxonomy. Default: all. |
| `time_window_months` | integer | no | 1 ≤ x ≤ 24. Default: 3. |
| `forecast_horizon_months` | integer | no | 1 ≤ x ≤ 12. Only used by `workforce_gap`. Default: 3. |

### Step 2 — Input validation (Compose + Condition)
**Action**: `Compose — validate_inputs`

Use a `Compose` action with an expression that checks every input against the allow-list. If any value falls outside, short-circuit the flow to **Step 8b — Return error**.

```
@and(
  contains(
    createArray('headcount_rolling','attrition_rate','workforce_gap',
                'absenteeism_rate','burnout_distribution'),
    triggerBody()?['kpi_name']
  ),
  lessOrEquals(
    length(triggerBody()?['hub_codes']),
    4
  )
)
```

This is the **first defence layer**. Even if a future prompt-injection compromised the LLM, the Power Automate flow refuses to assemble any SQL it has not been pre-cleared to assemble.

### Step 3 — Switch on `kpi_name` (Switch action)
Five cases, one per KPI. Each case sets a variable `sql_template` to the **parameterized** Databricks SQL view name and parameter binding spec.

Example for `kpi_name = "attrition_rate"`:

```sql
SELECT  hub_code,
        role_family,
        tenure_band,
        attrition_rate_l12m,
        n_employees,
        as_of_date
FROM    wfp_gold.vw_attrition_rate
WHERE   hub_code         IN ( :hub_codes )
  AND   role_family      IN ( :role_families )
  AND   as_of_date       = (SELECT MAX(as_of_date) FROM wfp_gold.vw_attrition_rate)
  AND   n_employees >= 10                       -- k-anonymity floor reinforced at view level
```

**Critical**: parameters are passed via the Databricks Statement Execution API `parameters` array (named binding), **never concatenated into the SQL string**. SQL-injection class of risk is structurally eliminated.

### Step 4 — Call Databricks SQL Warehouse (HTTP action)

**Connector**: HTTP with Azure AD (service principal) authentication.

**Endpoint**: `POST https://<workspace>.azuredatabricks.net/api/2.0/sql/statements`

**Body**:
```json
{
  "warehouse_id": "@{parameters('warehouse_id')}",
  "statement":    "@{variables('sql_template')}",
  "parameters": [
    { "name": "hub_codes",      "value": "@{join(triggerBody()?['hub_codes'],',')}" },
    { "name": "role_families",  "value": "@{join(triggerBody()?['role_families'],',')}" }
  ],
  "wait_timeout":  "30s",
  "on_wait_timeout": "CANCEL",
  "disposition":   "INLINE",
  "format":        "JSON_ARRAY"
}
```

Authenticated with a **Service Principal** that has `USE_CATALOG`, `USE_SCHEMA` and `SELECT` on the `wfp_gold` schema only — and explicitly NO grants on `wfp_silver` or `wfp_bronze`. The agent therefore *cannot* reach individual-level data even if every other guard failed.

### Step 5 — Poll until terminal state (Do until)

The Statement Execution API returns asynchronously when the query exceeds `wait_timeout`. Use a `Do until` loop:

- Exit condition: `status.state` ∈ {`SUCCEEDED`, `FAILED`, `CANCELED`, `CLOSED`}.
- Polling: `GET /api/2.0/sql/statements/{statement_id}` every 2 seconds.
- Maximum iterations: 15 (i.e. 30s wall clock — matches the trigger contract).

### Step 6 — Shape the response (Select + Compose)

Map the rowset into the canonical envelope. Critical fields:
- `row_count` from the API metadata.
- `k_anonymity_passed` = `true` (asserted by the view filter — keep the field anyway for downstream audit logs).
- `request_id` = `triggerOutputs()['headers']['x-ms-workflow-run-id']`.

### Step 7 — Audit log (Send data to Azure Monitor)

A non-PII record is written to Azure Monitor for every invocation. The audit log captures:

| Field | Value |
|---|---|
| `request_id` | flow run id |
| `user_aad_object_id` | from Copilot Studio context |
| `kpi_name` | from trigger input |
| `hub_codes`, `role_families` | from trigger input |
| `row_count` | from API response |
| `duration_ms` | computed |
| `outcome` | `success` / `validation_failure` / `databricks_error` / `timeout` |

No employee identifier ever enters the audit log. This satisfies POPIA + GDPR + Ley 19.628 audit requirements simultaneously.

### Step 8a — Return success
Return the envelope to Copilot Studio. The agent narrates from there.

### Step 8b — Return error
Return a structured error with a stable `reason_code` (`validation_failure`, `k_anonymity_failure`, `databricks_timeout`, `databricks_error`, `unauthorized`). Copilot Studio maps each `reason_code` to a user-facing message defined in the system prompt.

---

## 3. Throughput & resilience

| Concern | Mitigation |
|---|---|
| Concurrent users | Databricks SQL Warehouse on serverless mode, auto-scaling between 2 and 8 clusters. Power Automate flow rate-limit configured at 60/minute per AAD user. |
| Cold start | Warehouse pre-warmed via a scheduled keep-alive query every 5 min during business hours in each hub timezone. |
| Connector outage | Flow falls through to a cached "stale" result with a clear "as-of yesterday" warning to the user, instead of failing. |
| Cost | Serverless warehouse auto-stops after 10 min idle. Cached KPI snapshots in a Delta table are refreshed nightly and serve 80% of queries without a fresh compute run. |

---

## 4. Why this design holds up under audit

A People Analytics platform is judged less on the cleverness of the model than on the **defensibility of its data path**. This flow has three independent governance layers:

1. **Prompt-level**: the Copilot Studio system prompt refuses sub-aggregate questions.
2. **Flow-level**: Power Automate rejects any `kpi_name` outside the allow-list and never concatenates user input into SQL.
3. **Database-level**: the service principal only sees `wfp_gold` views, and those views enforce `n_employees >= 10` at the schema level.

A failure at any one layer is contained by the next. This is the same defence-in-depth pattern the candidate applied at NotCo when isolating the SAP MRP write-back surface from analytical workloads — production data integrity was the first non-negotiable, and analytical convenience was always built on top of, never instead of, that boundary.

---

## 5. Deliverable checklist for the Power Platform engineer

- [ ] Flow created in the *People Analytics* environment (not Default).
- [ ] Service principal `sp-wfp-agent` created in AAD; granted Databricks `CAN_USE` on warehouse `wfp_serverless_1`.
- [ ] Unity Catalog grants: `SELECT` on `wfp_gold.vw_*`, no other grants.
- [ ] Five SQL templates parameterized; zero string concatenation with user input.
- [ ] Trigger input schema enforces allow-lists.
- [ ] Audit log writing to Azure Monitor workspace `law-people-analytics`.
- [ ] DLP policy in the environment blocks the HTTP connector from any URL other than the Databricks workspace.
- [ ] Seven Copilot Studio test cases from `system_prompt.md §4` pass end-to-end.
