# The MRP → Workforce Planning Analogy

> *The bill of materials of an industrial operation is half reagents and half people. We solve the first one with MRP. We solve the second one with spreadsheets and gut feel. This document closes that gap.*

---

## 1. Why this analogy is not metaphorical

Material Requirements Planning (MRP) is, at its mathematical core, a **netting algorithm over a capacity-constrained directed acyclic graph**:

```
Net Requirement(t) = Gross Requirement(t) − On-Hand Inventory(t) − Scheduled Receipts(t) + Safety Stock
```

Workforce Planning answers the same equation against the same algebra, with three substitutions:

| MRP term | Workforce equivalent | Unit |
|---|---|---|
| Gross Requirement | Demanded FTE per role × period | head-count |
| On-Hand Inventory | Current active headcount in role | head-count |
| Scheduled Receipts | Hires in pipeline + returning leave | head-count |
| Safety Stock | Bench / cross-trained reserve | head-count |
| Net Requirement | **Workforce gap** | head-count |

When `Net Requirement(t) > 0`, the operation enters a **capacity stockout** — and just as in MRP, the cost of that stockout is a function of (a) the criticality of the role, (b) the lead time to replenish, and (c) the duration of the gap.

The candidate previously closed this exact loop on the **materials side** at NotCo (SAP MRP + SQL + Power BI, –17% operational cost). This framework closes it on the **people side**.

---

## 2. Formal model

### 2.1 Workforce inventory equation

Let:
- $H_{r,h}(t)$ = active headcount in role $r$, hub $h$, at time $t$
- $D_{r,h}(t)$ = demanded headcount (from operational plan / S&OP)
- $P_{r,h}(t)$ = pipeline receipts (offers signed, returning from leave) maturing at $t$
- $A_{r,h}(t)$ = expected attrition over $[t, t+1]$
- $S_{r,h}$ = safety stock (bench) target for role $r$, hub $h$
- $G_{r,h}(t)$ = **workforce gap**

Then:

$$
G_{r,h}(t) = D_{r,h}(t) + S_{r,h} - \big[H_{r,h}(t) - A_{r,h}(t) + P_{r,h}(t)\big]
$$

A positive $G_{r,h}(t)$ is a **planned stockout** — a vacancy that, given the role's lead time $L_r$, must trigger a requisition no later than $t - L_r$.

### 2.2 Reorder point — the predictive trigger

In MRP, the reorder point is:

$$
\text{ROP} = \bar{D} \cdot L + Z \cdot \sigma_D \cdot \sqrt{L}
$$

The workforce equivalent uses **predicted attrition probability** in place of demand variability:

$$
\text{Hiring Trigger}_{r,h}(t) = L_r \cdot \mathbb{E}[A_{r,h}(t : t+L_r)] + Z \cdot \sigma_{A_{r,h}} \cdot \sqrt{L_r}
$$

where $\mathbb{E}[A_{r,h}]$ is supplied by the ML attrition classifier (see `src/ml_models/attrition_predictor.py`) and $Z$ encodes the operational tolerance for a stockout (e.g., $Z=1.65$ for 95% service level on critical roles).

### 2.3 Service level — the executive trade-off

Service level on critical roles is the operational analog of MRP fill rate:

$$
\text{SL}_r = 1 - \frac{\sum_{h,t} \max(0, G_{r,h}(t))}{\sum_{h,t} D_{r,h}(t)}
$$

This becomes a single number the COO and VP of People can argue over — the same way Operations and Supply Chain argue over fill rate.

---

## 3. The lead-time problem (why this matters more for people than for reagents)

| Resource | Typical lead time | Implication |
|---|---|---|
| Specialty reagent | 4–9 weeks | Recoverable inside a quarter |
| Generic process operator | 6–10 weeks | Recoverable inside a quarter |
| **Class-B-licensed shift supervisor (mining)** | **4–9 months** | Requisition must be opened *before* the resignation event |
| **Process engineer with 5+ years SAP MRP** | **6–12 months** | Cannot be solved with agency contractors |
| Plant manager | 9–18 months | A surprise vacancy is an operational crisis |

Conclusion: **for critical industrial roles, reactive hiring is mathematically infeasible**. The only viable posture is predictive — i.e., open the requisition based on attrition *probability*, not attrition *event*.

This is the operational reason the ML layer of this framework is not a vanity feature. It is the **reorder-point oracle**.

---

## 4. How the four modules of this repository implement the model

| Equation component | Implemented in |
|---|---|
| Data on $H_{r,h}(t)$ — current state | `src/data_pipeline/synthetic_data_generator.py` (Bronze/Silver tables) |
| Predicted $A_{r,h}(t : t+L_r)$ — attrition probability | `src/ml_models/attrition_predictor.py` |
| Pipeline $P_{r,h}(t)$ — recruitment intake | Power Apps write-back surface (described in `src/agent/`) |
| Demand $D_{r,h}(t)$ — operational plan signal | Read from S&OP planning tables (mocked in Gold layer) |
| Gap $G_{r,h}(t)$ and Service Level $\text{SL}_r$ | DAX measures in `powerbi/dax_measures.dax` |
| Executive surface | Power BI report + Copilot Studio agent in Teams |

Each component is independently testable and independently deployable — the same modular discipline applied to the MRP rebuild at NotCo.

---

## 5. What this framework deliberately is *not*

- **Not a generic HR dashboard.** Tenure histograms and engagement averages are diagnostic, not prescriptive. This framework outputs a netted requirements plan with a service-level guarantee.
- **Not a black box.** Every prediction is decomposed via SHAP and traced back to operational drivers (overtime, span of control, commute distance, certification expiry), so the HRBP can act on the cause, not the symptom.
- **Not a one-shot model.** Retraining is scheduled monthly via Databricks Workflows; drift on key features triggers an MLflow alert.

---

## 6. Reference reading bridging the two domains

- Orlicky, J. (1975) *Material Requirements Planning* — the original MRP formalism.
- Cappelli, P. (2008) *Talent on Demand* — the supply-chain framing of workforce planning.
- Bersin, J. (2019) *Predictive Workforce Analytics* — practitioner state of the art.
- The candidate's own NotCo project documentation — applied MRP rebuild at industrial scale.

---

*The shop floor doesn't care whether the stockout is sodium hydroxide or a shift supervisor — production stops either way. This document is the bridge between those two stockouts.*
