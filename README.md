# Global Workforce Productivity & Analytics Framework

> **A predictive workforce planning system that treats human capital as a capacity-constrained resource — applying MRP/supply-chain logic to people analytics across a multi-hub industrial operation.**

![status](https://img.shields.io/badge/status-portfolio--ready-success)
![python](https://img.shields.io/badge/python-3.11-blue)
![databricks](https://img.shields.io/badge/runtime-Databricks%2014.3%20LTS-FF3621)
![ml](https://img.shields.io/badge/ml-scikit--learn%20%7C%20XGBoost-F7931E)
![bi](https://img.shields.io/badge/bi-Power%20BI%20%7C%20DAX-F2C811)
![ai](https://img.shields.io/badge/ai-Copilot%20Studio%20%7C%20Power%20Automate-742774)
![ci](https://github.com/your-handle/global-workforce-productivity-framework/actions/workflows/ci.yml/badge.svg)
![license](https://img.shields.io/badge/license-MIT-lightgrey)

---

## 1. Executive Summary

This repository contains a production-grade reference implementation of an **end-to-end People Analytics & Workforce Planning platform** designed for a multinational chemical-mining operation with hubs in **Chile, Greece, India, and South Africa**.

The platform answers a single strategic question that executive leadership cannot ignore:

> *"Which of our critical-skill positions will be empty in 90 days, where, and what is the operational cost of that capacity gap?"*

The framework is built around a core thesis: **qualified personnel are the binding constraint of any industrial operation, and workforce planning is mathematically isomorphic to Material Requirements Planning (MRP).** A stockout of certified shift operators in a mining concentrator halts production exactly the same way a stockout of reagents does — except that the lead time to "reorder" a Class-B-licensed shift supervisor is 4–9 months, not 4–9 weeks.

This project industrializes that insight into a working stack: synthetic-but-realistic global HR data → Databricks ML pipeline → predictive attrition scoring → Copilot Studio AI agent for non-technical leaders → Power BI executive layer.

---

## 2. Strategic Context & Candidate Background

This portfolio is purpose-built for the **People Analytics & Productivity Engineering** function inside an organizational effectiveness mandate at a global chemical-mining company.

| Dimension | Background |
|---|---|
| **Core engineering** | Industrial Civil Engineer, **Universidad Católica del Norte** (Chile). Specialization: process optimization and operational capacity modeling. |
| **Data analytics** | **Higher Diploma in Science in Data Analytics, City College Dublin** (Ireland). International coding standards, version control, testing discipline. |
| **Prior commercial impact** | **–17% operational cost** achieved at NotCo by re-architecting SAP MRP reporting in **SQL + Power BI**, eliminating stock-outs through demand-signal analytics. The same mathematical chassis underlies this framework. |
| **Field operations** | Operational control, shift management and man-hour governance in mining (**Faena Candelaria**). Direct exposure to the cost of unplanned headcount gaps in 24/7 continuous operations. |

The MRP-to-workforce analogy is not rhetorical — it is the literal translation of methods this candidate has already deployed in commercial production at industrial scale.

---

## 3. The MRP → Workforce Analogy (Technical Thesis)

| Classical MRP concept | Workforce Planning equivalent | Operational consequence of failure |
|---|---|---|
| SKU master record | Critical role / skill family | Wrong role taxonomy → invisible capacity gaps |
| Bill of Materials (BOM) | Crew composition per shift / per faena | Under-crewed shifts → safety incidents, derating |
| Lead time | Time-to-hire + time-to-certify | 4–9 months for licensed operators vs. 4–9 weeks for reagents |
| Safety stock | Bench strength / cross-trained reserve | Zero bench → single point of failure |
| MRP run / netting | Headcount projection vs. open requisitions | Reactive hiring → 2–3x agency cost premium |
| Stockout | Critical-role vacancy | Plant slowdown, lost production tonnes |
| Reorder point | Predictive attrition trigger | Hire *before* the resignation, not after |

See [`docs/mrp-analogy.md`](docs/mrp-analogy.md) for the full mathematical formulation.

---

## 4. Simulated Financial Impact

Conservative back-of-envelope on a 4-hub, ~8,000-FTE operation, calibrated against published industrial benchmarks and the synthetic dataset bundled with this repo.

| Lever | Mechanism | Annualized impact (USD) |
|---|---|---|
| Reduction in unplanned attrition of critical roles | Predictive scoring + 90-day retention playbook | **$2.4M – $3.8M** |
| Reduction in agency/contractor premium | Anticipatory hiring replaces reactive sourcing | **$1.1M – $1.6M** |
| Avoided production derating from crew gaps | Workforce-MRP gap projections feed S&OP | **$3.0M – $5.2M** |
| Manager self-service via AI agent (no analyst ticket queue) | ~1,400 analyst-hours/year reallocated | **$160k – $220k** |
| **Total simulated annualized impact** | | **$6.7M – $10.8M** |

Methodology, assumptions and sensitivity ranges are documented in [`docs/financial-impact.md`](docs/financial-impact.md).

---

## 5. Architecture

![Architecture](docs/images/architecture.svg)

The platform follows a **medallion architecture** on Databricks (Bronze → Silver → Gold) with three consumption surfaces layered on top of the Gold tier:

1. **Power BI** for executive and HRBP dashboards (DAX semantic layer over Databricks SQL Warehouse).
2. **Copilot Studio agent** in Microsoft Teams for natural-language access by non-technical leaders.
3. **Power Apps + Power Automate** for write-back workflows (retention actions, requisition triggers).

Governance, lineage and PII masking are enforced at the Unity Catalog layer — individual-level data never leaves the Gold-aggregate boundary that feeds the AI agent.

---

## 6. Technology Stack

| Layer | Technology | Role in framework |
|---|---|---|
| **Storage & compute** | Azure Data Lake Storage Gen2, Databricks (Delta Lake, Unity Catalog) | Single source of truth, lineage, row-level security |
| **Data engineering** | PySpark, Delta Live Tables, dbt-style modular SQL | Bronze → Silver → Gold transformation |
| **Machine learning** | scikit-learn, XGBoost, MLflow | Attrition classifier, model registry, monitoring |
| **Orchestration** | Databricks Workflows, GitHub Actions | Scheduled retraining, CI/CD |
| **AI agent** | Microsoft Copilot Studio, Azure OpenAI (GPT-4o) | Natural-language interface for leaders |
| **Automation** | Power Automate, Power Apps | Teams → Databricks bridge, retention workflows |
| **Visualization** | Power BI Premium, DAX | Executive semantic layer |
| **Languages** | Python 3.11, SQL (Databricks dialect), DAX, M (Power Query) | |
| **Engineering practice** | pytest, ruff, mypy, pre-commit, GitHub Actions, semantic versioning | International coding standards (Dublin HDip discipline) |

---

## 7. Repository Structure

```
global-workforce-productivity-framework/
├── .github/workflows/              # CI/CD: lint, test, scheduled model retraining
├── docs/
│   ├── mrp-analogy.md              # The technical thesis
│   ├── architecture.md             # System architecture deep-dive
│   ├── financial-impact.md         # Simulated impact methodology
│   ├── implementation-guide.md     # Step-by-step deployment
│   └── images/                     # Diagrams (SVG)
├── notebooks/                      # Databricks notebooks (exploratory + reproducible)
│   ├── 01_eda_workforce_data.py
│   ├── 02_feature_engineering.py
│   └── 03_attrition_model_training.py
├── src/
│   ├── data_pipeline/
│   │   └── synthetic_data_generator.py    # OOP synthetic global HR dataset
│   ├── ml_models/
│   │   ├── features.py                    # Burnout Index, tenure curves
│   │   ├── attrition_predictor.py         # OOP classifier
│   │   └── evaluation.py                  # Precision/Recall/ROC-AUC + SHAP
│   ├── agent/
│   │   ├── system_prompt.md               # Copilot Studio governed prompt
│   │   └── power_automate_flow.md         # Teams ↔ Databricks bridge design
│   └── utils/logger.py
├── sql/
│   ├── gold_workforce_kpis.sql            # Semantic layer for Power BI
│   └── databricks_warehouse_views.sql
├── powerbi/
│   ├── data_model_design.md               # Star schema specification
│   ├── dax_measures.dax                   # All DAX formulas
│   └── dashboard_mockup.html              # Visual reference
├── data/                                   # .gitkeep — synthetic data generated at runtime
├── tests/                                  # pytest suites
├── requirements.txt
├── pyproject.toml
└── README.md
```

---

## 8. Quickstart

```bash
# 1. Clone and set up environment
git clone https://github.com/your-handle/global-workforce-productivity-framework.git
cd global-workforce-productivity-framework
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 2. Generate the synthetic global workforce dataset (8,000 FTEs, 4 hubs, 36 months of history)
python -m src.data_pipeline.synthetic_data_generator --employees 8000 --output data/workforce.parquet

# 3. Train the attrition model and persist artifacts
python -m src.ml_models.attrition_predictor --data data/workforce.parquet --output models/

# 4. Run the test suite
pytest tests/ -v
```

For the Databricks deployment path, see [`docs/implementation-guide.md`](docs/implementation-guide.md).

---

## 9. Key Modules — Direct Links

| # | Module | What it demonstrates |
|---|---|---|
| 1 | [Synthetic data generator](src/data_pipeline/synthetic_data_generator.py) | OOP design, deliberate business biases by hub, reproducible randomness |
| 2 | [Feature engineering](src/ml_models/features.py) | Operational Burnout Index, tenure curves, role-criticality encoding |
| 3 | [Attrition predictor](src/ml_models/attrition_predictor.py) | Gradient Boosting classifier, MLflow-compatible, stratified CV |
| 4 | [Copilot Studio system prompt](src/agent/system_prompt.md) | GDPR-compliant governance, aggregation-only guarantees |
| 5 | [Power Automate flow design](src/agent/power_automate_flow.md) | Teams → Databricks SQL Warehouse → structured response |
| 6 | [Power BI data model](powerbi/data_model_design.md) | Star schema, role-based security, rolling-window measures |
| 7 | [DAX measure library](powerbi/dax_measures.dax) | Rolling headcount, absenteeism rate, ML-driven gap projection |
| 8 | [MRP analogy thesis](docs/mrp-analogy.md) | Mathematical bridge from supply chain to workforce |

---

## 10. Engineering Standards

This repository follows the international software-engineering practices instilled during the Dublin HDip programme and reinforced in commercial production at NotCo:

- **Strict typing** via `mypy` (no `Any` in public interfaces).
- **Deterministic linting** via `ruff` + `black` enforced in pre-commit and CI.
- **Test coverage gate** at 80% via `pytest --cov`.
- **Reproducible randomness** — every stochastic component is seeded.
- **Configuration as code** — no hard-coded paths, environment-driven via `pydantic-settings`.
- **Conventional Commits** + semantic versioning.
- **Branch protection** with required status checks (see `.github/workflows/ci.yml`).

---

## 11. License

MIT — see [LICENSE](LICENSE). The synthetic dataset is generated procedurally and contains no real personal data.

---

*Built by an Industrial Civil Engineer who has seen, on the shop floor, what a single missing certified operator costs per shift — and who has already shipped the SQL/Power BI/MRP chassis that this framework formalizes for people.*
