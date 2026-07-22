"""Configuration module for the Financial Transactions project."""

from __future__ import annotations

from typing import Any

import yaml
from pydantic import BaseModel


class StreamingConfig(BaseModel):
    """Configuration for Finnhub streaming and REST API ingestion."""

    finnhub_api_key: str = ""
    finnhub_ws_url: str = "wss://ws.finnhub.io"
    finnhub_rest_url: str = "https://finnhub.io/api/v1"
    finnhub_symbols: list[str] = []
    batch_interval_seconds: int = 30
    finnhub_poll_interval_seconds: int = 10
    checkpoint_base: str = "/Workspace/checkpoints/financial-anomaly"
    max_records_per_batch: int = 1000
    watermark_delay: str = "2 minutes"
    landing_zone_path: str = "dbfs:/Volumes/mlops_dev/financial_transactions/streaming_landing/trades"


class HistoricalConfig(BaseModel):
    """Configuration for Alpha Vantage historical data."""

    alphavantage_api_key: str = ""
    alphavantage_base_url: str = "https://www.alphavantage.co/query"
    symbols: list[str] = []
    interval: str = "5min"
    outputsize: str = "compact"
    rate_limit_sleep: int = 12
    max_calls_per_day: int = 25


class DriftConfig(BaseModel):
    """Configuration for drift detection."""

    reference_window_days: int = 30
    detection_interval_minutes: int = 60
    psi_threshold: float = 0.2
    js_divergence_threshold: float = 0.1
    performance_degradation_threshold: float = 0.05


class RetrainingConfig(BaseModel):
    """Configuration for automated retraining."""

    min_new_records: int = 5000
    cooldown_hours: int = 6
    max_retrain_per_day: int = 4


class ChampionChallengerConfig(BaseModel):
    """Configuration for champion/challenger model comparison."""

    primary_metric: str = "pr_auc"
    secondary_metrics: list[str] = ["f1_score", "precision", "recall"]
    min_improvement_threshold: float = 0.005
    require_all_metrics_improvement: bool = False


class ModelHyperparameters(BaseModel):
    """Hyperparameters for a single model."""

    # Allows arbitrary hyperparameters per model type
    model_config = {"extra": "allow"}


class ProjectConfig(BaseModel):
    """Main project configuration loaded from YAML.

    Handles feature specifications, catalog details, experiment parameters,
    streaming config, drift config, and multi-model tournament settings.
    """

    num_features: list[str]
    cat_features: list[str]
    target: str
    catalog_name: str
    schema_name: str
    parameters: dict[str, Any]
    experiment_name_basic: str | None = None
    experiment_name_custom: str | None = None
    models: dict[str, dict[str, Any]] | None = None
    champion_challenger: ChampionChallengerConfig = ChampionChallengerConfig()
    streaming: StreamingConfig = StreamingConfig()
    historical: HistoricalConfig = HistoricalConfig()
    drift: DriftConfig = DriftConfig()
    retraining: RetrainingConfig = RetrainingConfig()

    @classmethod
    def from_yaml(cls, config_path: str, env: str = "dev") -> ProjectConfig:
        """Load and parse configuration from a YAML file.

        :param config_path: Path to the YAML configuration file
        :param env: Environment name (prd, acc, or dev)
        :return: ProjectConfig instance
        """
        import logging
        import os
        import tempfile

        import mlflow

        # Suppress Spark Connect configuration warnings that are non-fatal but noisy
        logging.getLogger("pyspark.sql.connect.client.logging").setLevel(logging.CRITICAL)

        # Force MLflow to use a system temporary directory instead of the current working directory.
        # This is critical on Windows to prevent PermissionError [WinError 32] when MLflow
        # tries to clean up temporary artifact directories.
        temp_dir = os.path.join(tempfile.gettempdir(), "mlflow_tmp")
        os.makedirs(temp_dir, exist_ok=True)
        os.environ["MLFLOW_TMP_DIR"] = temp_dir

        # Attempt to set MLflow URIs for Databricks.
        # We check for credentials first to avoid MlflowException on local runs without auth.
        is_local = True
        try:
            # If we are in Databricks, this is safe and expected.
            if "DATABRICKS_RUNTIME_VERSION" in os.environ:
                mlflow.set_tracking_uri("databricks")
                mlflow.set_registry_uri("databricks-uc")
                is_local = False
            else:
                # If local, try to use databricks-sdk to see if credentials exist.
                # We try the profile matching our environment name first.
                from databricks.sdk import Config

                try:
                    db_cfg = Config(profile=env)
                    if db_cfg.host:
                        os.environ["DATABRICKS_CONFIG_PROFILE"] = env
                        mlflow.set_tracking_uri("databricks")
                        mlflow.set_registry_uri("databricks-uc")
                        is_local = False
                except Exception:
                    # Fallback to default credential discovery
                    db_cfg = Config()
                    if db_cfg.host:
                        mlflow.set_tracking_uri("databricks")
                        mlflow.set_registry_uri("databricks-uc")
                        is_local = False
        except Exception:
            pass

        if is_local:
            # If no credentials found or other error, fallback to local tracking
            # to avoid the spark.mlflow.modelRegistryUri restricted config error in Spark Connect.
            try:
                # Use a proper URI for local tracking to avoid CWD locks on Windows
                local_path = os.path.abspath("mlruns")
                os.makedirs(local_path, exist_ok=True)
                local_uri = local_path.replace(os.sep, "/")
                mlflow.set_tracking_uri(f"file:///{local_uri}")
            except Exception:
                pass

        if env not in ["prd", "acc", "dev"]:
            raise ValueError(f"Invalid environment: {env}. Expected 'prd', 'acc', or 'dev'")

        with open(config_path) as f:
            config_dict = yaml.safe_load(f)
            
            # If local, strip leading slashes from experiment names to avoid path issues
            if is_local:
                if "experiment_name_basic" in config_dict:
                    config_dict["experiment_name_basic"] = config_dict["experiment_name_basic"].lstrip("/")
                if "experiment_name_custom" in config_dict:
                    config_dict["experiment_name_custom"] = config_dict["experiment_name_custom"].lstrip("/")

            config_dict["catalog_name"] = config_dict[env]["catalog_name"]
            config_dict["schema_name"] = config_dict[env]["schema_name"]

            # Parse nested configs
            if "streaming" in config_dict:
                config_dict["streaming"] = StreamingConfig(**config_dict["streaming"])
            if "historical" in config_dict:
                config_dict["historical"] = HistoricalConfig(**config_dict["historical"])
            if "drift" in config_dict:
                config_dict["drift"] = DriftConfig(**config_dict["drift"])
            if "retraining" in config_dict:
                config_dict["retraining"] = RetrainingConfig(**config_dict["retraining"])
            if "champion_challenger" in config_dict:
                config_dict["champion_challenger"] = ChampionChallengerConfig(**config_dict["champion_challenger"])

            return cls(**config_dict)


class Tags(BaseModel):
    """Model for MLflow tags."""

    git_sha: str
    branch: str
    run_id: str | None = None

    @classmethod
    def from_dbutils(cls, dbutils: Any) -> Tags:
        """Create Tags from dbutils widgets with defaults.

        This handles cases where widgets might not be defined in the session.
        """
        try:
            git_sha = dbutils.widgets.get("git_sha")
        except Exception:
            git_sha = "dev"

        try:
            branch = dbutils.widgets.get("branch")
        except Exception:
            branch = "main"

        return cls(git_sha=git_sha, branch=branch)

    def to_dict(self) -> dict[str, str | None]:
        """Convert the Tags instance to a dictionary."""
        tags_dict = {"git_sha": self.git_sha, "branch": self.branch}
        if self.run_id is not None:
            tags_dict["run_id"] = self.run_id
        return tags_dict
