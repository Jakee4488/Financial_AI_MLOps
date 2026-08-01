# Financial AI MLOps

![Python](https://img.shields.io/badge/Python-3.11+-blue.svg)
![Databricks](https://img.shields.io/badge/Databricks-Asset%20Bundles-orange.svg)
![MLflow](https://img.shields.io/badge/MLflow-3.1.1-blue.svg)

## Introduction

**Financial AI MLOps** is an enterprise-grade machine learning operations project focused on detecting anomalies in financial market transactions. Built on Databricks, it provides a comprehensive end-to-end framework starting from real-time streaming data ingestion to automated model retraining and serving. 

The primary objective is to reliably capture financial data streams (e.g., via Finnhub WebSockets and REST API), process them using Delta Live Tables (DLT), generate predictive features, and serve robust anomaly detection models capable of identifying irregular market behaviors.

## Key Functionalities

This repository encompasses a complete MLOps lifecycle, broken down into the following core functionalities:

### 1. Data Ingestion (Streaming & Historical)
* **Real-time Streaming:** Consumes continuous websocket and REST API streams from the Finnhub API for real-time trade data (`finnhub_ingestion.yml`).
* **Historical Batching:** Periodically pulls historical market data using Alpha Vantage for robust training sets and baselining (`alphavantage_ingestion.yml`).

### 2. Data Processing & Feature Engineering (DLT)
* **Delta Live Tables (DLT):** A declarative pipeline architecture transforming raw data into high-value assets (`dlt_pipeline.yml`), triggered automatically by file arrival.
  * *Bronze:* Raw ingestion layer.
  * *Silver:* Cleaned, formatted, and validated transactional data.
  * *Gold:* Aggregated features ready for ML training and inference.
* **Feature Store Integration:** Centralized tracking and lookup of engineered features to maintain consistency between offline training and online serving.

### 3. Model Training — Three-Mode Architecture
The project implements a progressive training strategy with three operational modes:

* **Mode 1 — Discovery** (`train_discovery.py`): Runs a full 4-model tournament (XGBoost, LightGBM, Random Forest, Isolation Forest), registers the winner as Champion, and deploys immediately to 100% traffic. Used for initial bootstrapping.
* **Mode 2 — Incremental Retraining** (`train_incremental.py`): Identifies the top 2 performing architectures from prior runs, retrains only those, registers the winner as Challenger, and deploys as a 50/50 canary alongside the current Champion. Runs nightly.
* **Mode 3 — A/B Test Evaluation** (`evaluate_ab_test.py`): Evaluates the canary A/B test, promotes the Challenger to Champion if it outperforms, or rolls back to the previous Champion.

### 4. Advanced Monitoring & Observability
* **Data & Concept Drift Detection:** Continuously calculates Population Stability Index (PSI) and Jensen-Shannon Divergence on incoming live data against reference windows using a custom `DriftDetector`.
* **Automated Retraining:** Programmatic triggers that initiate a retraining pipeline if performance degrades or substantial drift is detected, subject to cooldown and daily limits.

---

## Deployment Strategies

To ensure zero-downtime, safe, and highly performant model deployments, this project employs advanced deployment and release strategies:

### Champion / Challenger Gating
Before any newly trained model is deployed to production, it must survive a "Champion vs. Challenger" validation phase. The system automatically benchmarks the Challenger against the currently deployed Champion across primary (PR AUC) and secondary (F1, Precision, Recall) metrics. A new model is only promoted if it proves definitively better based on configured thresholds.

### A/B Testing & Traffic Splitting
Production deployments support A/B testing directly within Databricks Model Serving. The incremental retraining workflow automatically deploys challengers as 50% canary traffic, and the `evaluate_ab_test.py` script concludes the experiment by comparing PR-AUC metrics and promoting or rolling back accordingly.

### Automated Rollbacks
Model serving includes a dedicated `rollback_manager`. If continuous monitoring detects severe performance degradation or latency spikes in the newest deployment, the system can automatically orchestrate a rollback to the previous known-good model state, minimizing business risk.

### CI/CD with Databricks Asset Bundles
Infrastructure as Code (IaC) and pipeline automation are handled using **Databricks Asset Bundles (DABs)** (`databricks.yml`). Changes merged to the main branch trigger GitHub Actions that automatically validate code, run tests, and deploy the updated resources (Jobs, DLT Pipelines, Workflows) to Databricks environments (Dev, Acc, Prd).

---

## Getting Started

For a comprehensive guide on setting up the infrastructure, running pipelines, and managing operations, please refer to our internal [Operational Documents](./Operational_Documents/):

* 🧭 [Project Structure Map](./Operational_Documents/PROJECT_STRUCTURE.md)
* 🚀 [Comprehensive MLOps Setup Guide](./Operational_Documents/COMPREHENSIVE_MLOPS_SETUP_GUIDE.md)
* ✅ [Pipeline Testing & Validation](./Operational_Documents/GETTING_STARTED_PIPELINE_TESTING.md)
* 📖 [Operations Runbook](./Operational_Documents/RUNBOOK.md)
* 🔄 [CI/CD Execution Graph](./Operational_Documents/CICD_EXECUTION_GRAPH.md)

*Note: Canonical configurations are found in `project_config.yml` and `pyproject.toml`.*
