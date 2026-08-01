# Comprehensive MLOps Setup Guide

This guide provides an end-to-end setup for:
- initializing ingestion and Delta Live Tables (DLT) pipelines,
- evaluating and selecting the best model,
- deploying the champion model to streaming inference,
- implementing automated nightly retraining (with drift-triggered retraining on top).

It is written for this repository's Databricks Asset Bundles (DAB) layout.

---

## 1) Architecture and Objectives

Target workflow:
1. **Ingest market data** into Bronze.
2. **Transform** Bronze -> Silver -> Gold features in DLT.
3. **Bootstrap with Discovery** (full 4-model tournament → immediate champion).
4. **Retrain incrementally** (top-2 architectures → canary deploy).
5. **Evaluate A/B test** and promote or rollback.
6. **Drift monitoring** triggers retraining if needed.

Core bundle resources:
- `resources/finnhub_ingestion.yml`       -> `financial_ingestion_workflow`
- `resources/alphavantage_ingestion.yml`   -> `financial_historical_ingestion`
- `resources/dlt_pipeline.yml`             -> `financial_streaming_pipeline` (DLT) + `financial_processing_workflow` (Job, file-arrival trigger)
- `resources/retraining_workflow.yml`      -> `financial_discovery_workflow` + `financial_retraining_workflow` + `financial_ab_testing_workflow`
- `resources/drift_monitoring.yml`         -> `drift_monitoring_job`

---

## 2) Prerequisites

### 2.1 Local + CLI

```powershell
.venv\Scripts\Activate.ps1
uv pip install -e ".[dev,test,streaming]"
databricks auth login
databricks bundle validate -t dev
```

> **Branch protection is active.** Never push directly to `main`. Always work on a
> `feature/*`, `fix/*`, `chore/*`, or `hotfix/*` branch and open a PR.
> See `protect_main.yml` and `CICD_EXECUTION_GRAPH.md` for the full flow.

### 2.2 Unity Catalog infrastructure

Run once (as principal with `CREATE CATALOG` permission):
- `setup_uc_infrastructure.sql`

This script provisions:
- `mlops_dev|acc|prd` catalogs
- `financial_transactions` schema in each catalog
- volumes:
  - `packages`
  - `streaming_landing`

### 2.3 Required privileges for pipeline/job principal

Grant on each environment (`dev`, `acc`, `prd`):
- `USE CATALOG`
- `USE SCHEMA`
- `CREATE TABLE`
- `SELECT`, `MODIFY` (recommended)
- `READ_VOLUME` on `streaming_landing`
- `WRITE_VOLUME` on `streaming_landing` (for data writers)

---

## 3) Initialize Data Ingestion

The DLT Bronze source path is configured as:
- `dbfs:/Volumes/<catalog>/<schema>/streaming_landing/trades`

Create the expected landing subfolder and upload sample files (dev):

```sql
-- Run in Databricks SQL
LIST 'dbfs:/Volumes/mlops_dev/financial_transactions/streaming_landing/';
```

If `trades/` is missing, create it by uploading at least one JSON file to:
- `dbfs:/Volumes/mlops_dev/financial_transactions/streaming_landing/trades/`

Expected JSON schema fields:
- `trade_id` (string)
- `symbol` (string)
- `price` (double)
- `volume` (double)
- `timestamp` (timestamp-compatible)
- `exchange` (string)

---

## 4) Deploy and Run DLT Pipeline

```powershell
databricks bundle deploy -t dev
databricks bundle run financial_streaming_pipeline -t dev
```

Alternatively, the `financial_processing_workflow` job triggers the DLT pipeline automatically on file arrival in the landing zone.

Validate medallion outputs:

```sql
SHOW TABLES IN mlops_dev.financial_transactions;

SELECT COUNT(*) AS bronze_count FROM mlops_dev.financial_transactions.bronze_trades;
SELECT COUNT(*) AS silver_count FROM mlops_dev.financial_transactions.silver_trades;
SELECT COUNT(*) AS gold_count   FROM mlops_dev.financial_transactions.gold_trade_features;
```

### Important migration note

If you changed Gold dataset semantics (streaming table -> materialized view style), you may need:

```sql
DROP TABLE IF EXISTS mlops_dev.financial_transactions.gold_trade_features;
```

Then rerun the pipeline.

---

## 5) Three-Mode Training Architecture

### 5.1 Mode 1 — Discovery (Initial Bootstrap)

Run the discovery workflow to perform a full 4-model tournament and bootstrap the first champion:

```powershell
databricks bundle run financial_discovery_workflow -t dev
```

This executes `train_discovery.py`, which:
1. Runs a full tournament: LightGBM, XGBoost, Random Forest, Isolation Forest.
2. Registers the winner as **Champion** in the UC Model Registry.
3. Deploys immediately to **100% production traffic**.

**Use this mode** for initial setup or after a full model reset.

### 5.2 Mode 2 — Incremental Retraining (Nightly)

The continuous retraining workflow runs on a nightly schedule:

```powershell
databricks bundle run financial_retraining_workflow -t dev
```

This executes `train_incremental.py`, which:
1. Identifies the **top 2 performing architectures** from prior MLflow runs.
2. Retrains only those 2 models on the latest Gold data.
3. Registers the winner as **Challenger**.
4. Deploys the Challenger as a **50% canary** alongside the current Champion.

### 5.3 Mode 3 — A/B Test Evaluation

After sufficient canary traffic, conclude the A/B test:

```powershell
databricks bundle run financial_ab_testing_workflow -t dev
```

This executes `evaluate_ab_test.py`, which:
1. Compares PR-AUC of the Champion vs Challenger.
2. If Challenger wins → **promotes to Champion** (100% traffic).
3. If Champion wins → **rolls back** to Champion only (100% traffic).

### Evaluation strategy (recommended)

Use these criteria in order:
1. **Primary metric**: `pr_auc` (best for anomaly class imbalance).
2. **Secondary metrics**: `f1_score`, `precision`, `recall`.
3. **Promotion threshold**: challenger must beat champion by configured minimum delta.
4. **Stability checks**: compare train/validation gap and recent batch behavior.

### Selection checklist

Promote only if all are true:
- challenger improves `pr_auc` beyond threshold,
- no critical regression in secondary metrics,
- artifacts/params/metrics are fully logged in MLflow,
- model passes smoke inference test on recent Gold data.

---

## 6) Deploy Champion to Streaming Inference

Model deployment is handled automatically by the training scripts:
- **Discovery mode**: deploys immediately to 100% via `AnomalyModelServing.deploy_or_update()`.
- **Incremental mode**: deploys as 50% canary via `AnomalyModelServing.deploy_canary()`.
- **A/B evaluation**: promotes to 100% via `AnomalyModelServing.promote_to_production()` or rolls back via `AnomalyModelServing.rollback()`.

Post-deploy validations:
- champion alias points to expected model version,
- inference endpoint/job can load model artifacts,
- anomaly outputs are produced for fresh records,
- rollback path is tested (`rollback_model.py`).

---

## 7) Weekly Automated Retraining

Current retraining schedule in `resources/retraining_workflow.yml` is **nightly**:
- `0 0 0 * * ?` (midnight UTC, every day)

To run weekly (example: Monday 02:00 UTC), change to:

```yaml
schedule:
  quartz_cron_expression: "0 0 2 ? * MON *"
  timezone_id: UTC
  pause_status: ${var.schedule_pause_status}
```

Then deploy:

```powershell
databricks bundle deploy -t dev
```

For production:
- set `schedule_pause_status` to `UNPAUSED` in `prd`,
- keep `dev` and `acc` paused unless testing schedule behavior.

---

## 8) Drift + Weekly Retraining Strategy (Recommended)

Use hybrid automation:
1. **Baseline cadence**: weekly/nightly retraining job (Mode 2 — incremental).
2. **Drift monitor** (`drift_monitoring_job`) runs every 30 minutes.
3. **Escalation policy**:
   - if drift exceeds threshold, trigger retraining immediately,
   - else wait for next scheduled cycle.
4. **A/B evaluation** (Mode 3) concludes any pending canary tests.

This balances model freshness and compute cost.

---

## 9) Promotion Flow Across Environments

Recommended promotion path:
1. `dev`: iterate quickly, fix pipeline/model issues.
2. `acc`: run full regression and acceptance checks.
3. `prd`: promote only validated bundle revision and model.

Commands:

```powershell
databricks bundle deploy -t acc
databricks bundle run financial_streaming_pipeline -t acc
databricks bundle run financial_retraining_workflow -t acc

databricks bundle deploy -t prd
databricks bundle run financial_streaming_pipeline -t prd
```

---

## 10) Operational Guardrails

- Do not manually create DLT target tables; let DLT own them.
- Run preflight table-name conflict checks from `setup_uc_infrastructure.sql`.
- Keep schema and source path stable across environments.
- Log all model metadata and git SHA for traceability.
- Test rollback after every champion promotion.

---

## 11) Go-Live Readiness Checklist

- UC infra exists in dev/acc/prd.
- Landing volume path exists and receives data.
- DLT run succeeds end-to-end (Bronze/Silver/Gold).
- Discovery workflow completes and champion is deployed.
- Incremental retraining workflow produces canary deployment.
- A/B test evaluation concludes and promotes/rolls back correctly.
- Nightly retraining schedule is configured and unpaused in target env.
- Drift monitor is active and alerting thresholds are validated.
