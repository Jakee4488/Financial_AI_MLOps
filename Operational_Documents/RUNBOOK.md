# Financial AI MLOps - Comprehensive Architecture & Runbook

This document serves as the single source of truth for the Enterprise Financial Market Anomaly Detection MLOps system. It provides a detailed architectural walkthrough, deployment guidelines, MLOps workflow documentation, and operational troubleshooting playbooks.

---

## 1. System Architecture

The project implements a real-time streaming MLOps architecture built entirely on Databricks. It identifies anomalous financial market transactions, trading behavior, and price action using streaming data and a multi-model evaluation process.

### 1.1 Data Flow & Medallion Architecture

```mermaid
graph TD
    A1[Finnhub WebSocket + REST] --> B[Bronze Layer<br/>Raw Ingestion]
    A2[Alpha Vantage REST] --> B
    
    subgraph Delta Live Tables
    B --> C[Silver Layer<br/>Cleaning & Filtering]
    C --> D[Gold Layer<br/>Feature Store & Aggregations]
    end
    
    D --> E[Model Training<br/>3-Mode Architecture]
    D --> F[Model Serving<br/>Real-time Scoring]
    
    E --> G[(MLflow Registry)]
    G --> F
    
    F --> H[Dashboard / Alerting]
    
    D --> I[Custom Drift Detector<br/>PSI + JS Divergence]
    I -.-> E
```

### 1.2 Core Technologies
- **Compute & Orchestration:** Databricks Asset Bundles (DABs), Delta Live Tables (DLT), Databricks Workflows.
- **Machine Learning:** MLflow (Tracking & Registry), Scikit-Learn, LightGBM, XGBoost.
- **Data Engineering:** PySpark, Delta Lake.
- **Monitoring & Data Drift:** Custom `DriftDetector` using PSI (Population Stability Index) + Jensen-Shannon Divergence (no external dependency).
- **Streaming Inputs:** Finnhub WebSocket + REST API (real-time trades), Alpha Vantage REST (historical context).
- **Branch Protection:** `protect_main.yml` enforces PR-only flow with naming convention + description checks.

---

## 2. Directory Structure

```text
.
├── dashboard/               # HTML/JS/CSS frontend for viewing anomalies
├── AB_testing_notebook/     # A/B testing notebook workspace (reserved)
├── project_config.yml       # Centralized hyperparameters, feature lists, and thresholds
├── databricks.yml           # Databricks Asset Bundles (DABs) configurations
├── pyproject.toml           # Python dependencies (uv/pip) and build system
├── Operational_Documents/   # Runbooks, guides, reference docs (this folder)
│   ├── README.md
│   ├── RUNBOOK.md
│   ├── CICD_EXECUTION_GRAPH.md
│   ├── PROJECT_STRUCTURE.md
│   └── FUNCTION_AND_CONFIG_REFERENCE.md
├── resources/               # YAML definitions for Databricks infrastructure
│   ├── finnhub_ingestion.yml      # Finnhub streaming/REST ingestion job
│   ├── alphavantage_ingestion.yml # Alpha Vantage historical ingestion job
│   ├── dlt_pipeline.yml           # DLT pipeline + file-arrival processing workflow
│   ├── retraining_workflow.yml    # 3-mode retraining: discovery, incremental, A/B
│   └── drift_monitoring.yml       # Scheduled drift detection job
├── .github/workflows/
│   ├── ci.yml               # Lint, test, bundle validate, build
│   ├── cd.yml               # Deploy dev → acc → prd
│   ├── protect_main.yml     # Branch protection, PR naming, draft check
│   └── model_validation.yml # Manual model validation gate
├── scripts/                 # Entry-point scripts / Notebook tasks run by Databricks Jobs
│   └── financial/
│       ├── collect_finnhub_stream.py
│       ├── collect_alphavantage_history.py
│       ├── dlt_pipeline.py
│       ├── train_discovery.py          # Mode 1: full tournament → champion
│       ├── train_incremental.py        # Mode 2: top-2 retrain → canary
│       ├── train_tournament.py         # Legacy: 4-model tournament
│       ├── deploy_anomaly_model.py     # Legacy: champion/challenger gate
│       ├── evaluate_ab_test.py         # Mode 3: conclude A/B test
│       ├── detect_drift.py
│       ├── export_dashboard_metrics.py
│       └── rollback_model.py
└── src/                     # Core business logic module (financial_transactions)
    └── financial_transactions/
        ├── config.py        # All Pydantic config models
        ├── dlt/             # Bronze, Silver, Gold DLT helpers
        ├── features/        # Feature engineering + Feature Store manager
        ├── models/          # Model tournament, champion/challenger, base model
        ├── monitoring/      # PSI/JS drift detector, performance monitor, alerting
        ├── serving/         # Model serving, A/B testing, rollback manager
        └── streaming/       # Finnhub + AlphaVantage collectors, stream processor
```

---

## 3. Local Setup & Development

This project uses `uv` for lightning-fast Python dependency management and builds.

### 3.1 Environment Setup
1. **Install uv**: Follow the official guide to install `uv` (e.g., `curl -LsSf https://astral.sh/uv/install.sh | sh`).
2. **Create Virtual Environment**:
   ```bash
   uv venv
   source .venv/bin/activate  # On Windows: .venv\Scripts\activate
   ```
3. **Install Dependencies**:
   ```bash
   uv pip install -e ".[dev,test,streaming]"
   ```

### 3.2 Testing
The project uses `pytest` for unit and integration testing. Tests are located in the `tests/` directory.
```bash
# Run all tests with coverage
pytest tests/ --cov=src/financial_transactions
```

---

## 4. Deployment Guide (Databricks Asset Bundles)

All infrastructure (Pipelines, Jobs, Experiments) is declared as code using Databricks Asset Bundles (`databricks.yml`).

### 4.1 Prerequisites
- **Databricks CLI**: Must be installed and configured (`databricks configure`).
- **API Keys**: Ensure `FINNHUB_API_KEY` and `ALPHAVANTAGE_API_KEY` are available as environment variables or configured in your environment.

### 4.2 Environments
Target environments are configured in `databricks.yml`:
- `dev`: Development workspace (`mlops_dev` catalog).
- `acc`: Acceptance/Staging workspace (`mlops_acc` catalog).
- `prd`: Production workspace (`mlops_prd` catalog).

### 4.3 Deployment Commands
To build the Python wheel and deploy infrastructure to a specific target:
```bash
# Deploy to Development
databricks bundle deploy -t dev

# Deploy to Production
databricks bundle deploy -t prd
```

---

## 5. MLOps Workflow — Three-Mode Training Architecture

The core of this system is the progressive, autonomous training and evaluation engine.

### 5.1 Mode 1 — Discovery (`train_discovery.py`)
Used for initial bootstrapping or a full reset. Triggered manually via `financial-discovery-workflow`.

1. Runs a full 4-model tournament: **LightGBM**, **XGBoost**, **Random Forest**, **Isolation Forest**.
2. Registers the tournament winner as **Champion** in the UC Model Registry.
3. Deploys immediately to **100% production traffic**.

### 5.2 Mode 2 — Incremental Retraining (`train_incremental.py`)
Triggered via `financial-retraining-workflow` on a **nightly schedule** (`0 0 0 * * ?`).

1. Queries MLflow for the top 2 performing architectures from prior runs.
2. Retrains only those 2 models on the latest Gold data.
3. Registers the winner as **Challenger** (not Champion).
4. Deploys the Challenger as a **50% canary** alongside the current Champion for A/B testing.

### 5.3 Mode 3 — A/B Test Evaluation (`evaluate_ab_test.py`)
Triggered manually via `financial-ab-testing-workflow` after sufficient traffic.

1. Compares PR-AUC of the Champion vs Challenger.
2. If Challenger wins → **promotes to Champion** (100% traffic), deletes challenger alias.
3. If Champion wins → **rolls back** to Champion (100% traffic), deletes challenger alias.

Hyperparameters for all models are centrally managed in `project_config.yml`.

---

## 6. Data Drift & Monitoring

Data drift monitoring is orchestrated by `resources/drift_monitoring.yml`.

- **Job**: `financial-drift-monitoring`
- **Schedule**: Every 30 minutes (`0 */30 * * * ?`).
- **Mechanism**: `detect_drift.py` loads a reference window (last 30 days) and a current window (since yesterday) from `gold_trade_features`.
- **Metrics Evaluated**:
  - **PSI** (Population Stability Index) on numerical features — threshold `0.2`
  - **Jensen-Shannon Divergence** on categorical features — threshold `0.1`
- **Retraining Trigger**: If any feature drifts, OR model PR-AUC drops >5%, OR sufficient new records — `RetrainingTrigger` fires (subject to cooldown ≥6h and daily limit ≤4).
- **Alerting**: `AlertManager` sends webhook notification (Slack/Teams) and writes audit row to `drift_monitoring` Delta table.

---

## 7. Operational Playbooks & Troubleshooting

### Scenario A: Delta Live Tables (DLT) Pipeline Failures
- **Symptom**: `financial-streaming-dlt` pipeline fails or stops processing records.
- **Investigation**: 
  1. Check the DLT UI in Databricks.
  2. If the failure occurs at `bronze_ingest.py`, verify that the Finnhub API rate limits haven't been exceeded or that the payload schema hasn't changed.
  3. If running in batch mode (`continuous: false`), consider changing to `true` in `resources/dlt_pipeline.yml` for uninterrupted real-time streaming.
- **Resolution**: Adjust schema evolution settings or rotate API keys if rate-limited.

### Scenario B: High Volume of False Positives
- **Symptom**: The dashboard indicates a massive spike in detected anomalies during normal market conditions.
- **Investigation**:
  1. Manually trigger the `financial-drift-monitoring` job. Review the custom drift detector's PSI/JS reports in the `drift_monitoring` Delta table.
  2. Check `project_config.yml` to see if market volatility features have heavily drifted.
- **Resolution**: If structural market drift is confirmed, manually trigger the `financial-discovery-workflow` to run a full tournament and update the model baseline.

### Scenario C: Emergency Model Rollback
- **Symptom**: A newly deployed model exhibits severely degraded performance and is impacting downstream consumers.
- **Investigation**: Verify model performance via the dashboard and MLflow real-time metrics.
- **Resolution**: Execute the rollback script to immediately demote the current Champion and restore the previous approved version:
  ```bash
  # Can be executed via Databricks Workflows or a connected notebook
  python scripts/financial/rollback_model.py
  ```

### Scenario D: Missing Dashboard Metrics
- **Symptom**: The frontend dashboard is blank or shows stale data.
- **Investigation**:
  1. Verify the `export_dashboard_metrics.py` task is completing successfully.
  2. Ensure the Databricks Model Serving endpoint (if active) is accessible and not in a scaled-to-zero / cold-start state.

### Scenario E: Direct Push to Main — Branch Protection Triggered
- **Symptom**: `protect_main.yml` fires and the `block-direct-push` job fails. The commit is already on `main`.
- **Investigation**: Check who pushed and the commit SHA from the GitHub Actions log.
- **Resolution**:
  1. Revert the commit: `git revert <sha> && git push origin main`
  2. Apply the change correctly via a PR from a `feature/*` or `fix/*` branch.
  3. Ensure GitHub Branch Protection Rules are enabled under `Settings → Branches` to prevent recurrence.

### Scenario F: CI Skipped Unexpectedly
- **Symptom**: A push to `main` or `develop` did not trigger `ci.yml`.
- **Investigation**: Check if the commit only touched `Operational_Documents/**` or `README.md` — these paths are excluded via `paths-ignore` in `ci.yml` by design.
- **Resolution**: If CI should have run, ensure the commit includes at least one file outside the ignored paths.

### Scenario G: A/B Test Stuck in Canary State
- **Symptom**: The model serving endpoint is running 50/50 split indefinitely; no `evaluate_ab_test.py` has been run.
- **Investigation**:
  1. Verify both `champion` and `challenger` aliases exist in the UC Model Registry.
  2. Check if `financial-ab-testing-workflow` was triggered.
- **Resolution**: Manually trigger `financial-ab-testing-workflow` to conclude the A/B test. If the endpoint needs immediate rollback, run `rollback_model.py`.
