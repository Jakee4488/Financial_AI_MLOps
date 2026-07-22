"""
Financial DLT Pipeline Entrypoint

Defines Bronze, Silver, and Gold DLT tables for two independent data paths:
  - Historical (AlphaVantage OHLCV) → bronze_historical → silver_historical → gold_historical_features  (ML Training)
  - Streaming  (Finnhub trades)     → bronze_trades     → silver_trades     → gold_trade_features       (Live Inference)
"""

import dlt
from pyspark.sql import Window
from pyspark.sql import functions as F
from pyspark.sql.types import DoubleType, StringType, StructField, StructType, TimestampType

STREAMING_SOURCE_PATH = spark.conf.get(
    "financial.streaming_source_path",
    "dbfs:/Volumes/mlops_dev/financial_transactions/streaming_landing/trades",
)
HISTORICAL_SOURCE_PATH = spark.conf.get(
    "financial.historical_source_path",
    "dbfs:/Volumes/mlops_dev/financial_transactions/historical",
)

TRADE_SCHEMA = StructType(
    [
        StructField("trade_id", StringType(), True),
        StructField("symbol", StringType(), True),
        StructField("price", DoubleType(), True),
        StructField("volume", DoubleType(), True),
        StructField("timestamp", TimestampType(), True),
        StructField("exchange", StringType(), True),
    ]
)

# ─────────────────────────────────────────────────────────────────────────────
# Shared enrichment columns — applied identically to both Silver tables
# so the two Gold tables produce the same output schema.
# ─────────────────────────────────────────────────────────────────────────────

def _add_temporal_enrichment(df):
    """Add temporal features and trade classification columns.

    Shared by both silver_historical and silver_trades so that downstream
    Gold tables have identical schemas for model compatibility.
    """
    return (
        df
        .withColumn("hour_of_day", F.hour(F.col("timestamp")))
        .withColumn("minute_of_hour", F.minute(F.col("timestamp")))
        .withColumn("day_of_week", F.dayofweek(F.col("timestamp")))
        .withColumn(
            "is_weekend",
            F.when(F.dayofweek(F.col("timestamp")).isin(1, 7), True).otherwise(False),
        )
        .withColumn(
            "session_type",
            F.when(
                (F.hour(F.col("timestamp")) >= 14) & (F.hour(F.col("timestamp")) < 21),
                "regular",
            )
            .when(F.hour(F.col("timestamp")) < 14, "pre_market")
            .otherwise("after_hours"),
        )
        .withColumn(
            "trade_type",
            F.when(F.col("volume") >= 10000, "block")
            .when(F.col("volume") >= 100, "standard")
            .otherwise("odd_lot"),
        )
        .fillna({"volume": 0.0, "exchange": "US"})
        .withColumn("_processed_at", F.current_timestamp())
    )


def _add_gold_features(df):
    """Compute Gold-layer technical indicators from a Silver table.

    Shared by both gold_historical_features and gold_trade_features so the
    model trained on historical data can score against live Finnhub data
    using identical column names.
    """
    symbol_time_window = Window.partitionBy("symbol").orderBy("timestamp")
    symbol_rows_14 = Window.partitionBy("symbol").orderBy("timestamp").rowsBetween(-13, 0)

    return (
        df
        # Price change from previous trade
        .withColumn("prev_price", F.lag("price", 1).over(symbol_time_window))
        .withColumn(
            "price_change_pct",
            F.when(
                F.col("prev_price").isNotNull() & (F.col("prev_price") > 0),
                ((F.col("price") - F.col("prev_price")) / F.col("prev_price")) * 100,
            ).otherwise(0.0),
        )
        # Rolling statistics (14-period windows)
        .withColumn("rolling_avg_price_14", F.avg("price").over(symbol_rows_14))
        .withColumn("rolling_std_price_14", F.stddev("price").over(symbol_rows_14))
        .withColumn("rolling_avg_volume_14", F.avg("volume").over(symbol_rows_14))
        .withColumn("rolling_std_volume_14", F.stddev("volume").over(symbol_rows_14))
        # Volume z-score
        .withColumn(
            "volume_zscore",
            F.when(
                F.col("rolling_std_volume_14").isNotNull() & (F.col("rolling_std_volume_14") > 0),
                (F.col("volume") - F.col("rolling_avg_volume_14")) / F.col("rolling_std_volume_14"),
            ).otherwise(0.0),
        )
        # Price volatility (rolling std as proxy)
        .withColumn("price_volatility_1h", F.coalesce(F.col("rolling_std_price_14"), F.lit(0.0)))
        # Trade intensity (count in rolling window)
        .withColumn("trade_intensity_1m", F.count("*").over(symbol_rows_14))
        # VWAP deviation
        .withColumn(
            "vwap_14",
            F.when(
                F.sum("volume").over(symbol_rows_14) > 0,
                F.sum(F.col("price") * F.col("volume")).over(symbol_rows_14)
                / F.sum("volume").over(symbol_rows_14),
            ).otherwise(F.col("price")),
        )
        .withColumn(
            "vwap_deviation",
            F.when(
                F.col("vwap_14") > 0,
                ((F.col("price") - F.col("vwap_14")) / F.col("vwap_14")) * 100,
            ).otherwise(0.0),
        )
        # RSI approximation (14-period)
        .withColumn(
            "price_diff",
            F.col("price") - F.coalesce(F.col("prev_price"), F.col("price")),
        )
        .withColumn("gain", F.when(F.col("price_diff") > 0, F.col("price_diff")).otherwise(0.0))
        .withColumn(
            "loss", F.when(F.col("price_diff") < 0, F.abs(F.col("price_diff"))).otherwise(0.0)
        )
        .withColumn("avg_gain", F.avg("gain").over(symbol_rows_14))
        .withColumn("avg_loss", F.avg("loss").over(symbol_rows_14))
        .withColumn(
            "rsi_14",
            F.when(
                F.col("avg_loss") > 0,
                100 - (100 / (1 + F.col("avg_gain") / F.col("avg_loss"))),
            ).otherwise(50.0),
        )
        # Bollinger Band position
        .withColumn(
            "upper_band",
            F.col("rolling_avg_price_14") + 2 * F.col("rolling_std_price_14"),
        )
        .withColumn(
            "lower_band",
            F.col("rolling_avg_price_14") - 2 * F.col("rolling_std_price_14"),
        )
        .withColumn(
            "bollinger_position",
            F.when(
                (F.col("upper_band") - F.col("lower_band")) > 0,
                (F.col("price") - F.col("lower_band"))
                / (F.col("upper_band") - F.col("lower_band")),
            ).otherwise(0.5),
        )
        # MACD approximation (fast EMA - slow EMA proxy)
        .withColumn(
            "ema_12",
            F.avg("price").over(
                Window.partitionBy("symbol").orderBy("timestamp").rowsBetween(-11, 0)
            ),
        )
        .withColumn(
            "ema_26",
            F.avg("price").over(
                Window.partitionBy("symbol").orderBy("timestamp").rowsBetween(-25, 0)
            ),
        )
        .withColumn("macd_signal", F.col("ema_12") - F.col("ema_26"))
        # Bid-ask spread proxy
        .withColumn(
            "bid_ask_spread_pct",
            F.when(
                F.col("price") > 0,
                (F.col("rolling_std_price_14") / F.col("price")) * 100,
            ).otherwise(0.0),
        )
        # Select final feature columns (identical for both Gold tables)
        .select(
            "trade_id",
            "symbol",
            "price",
            "volume",
            "timestamp",
            "exchange",
            "hour_of_day",
            "minute_of_hour",
            "day_of_week",
            "session_type",
            "trade_type",
            "price_change_pct",
            "volume_zscore",
            "price_volatility_1h",
            "trade_intensity_1m",
            "vwap_deviation",
            "rsi_14",
            "macd_signal",
            "bollinger_position",
            "bid_ask_spread_pct",
            "_processed_at",
        )
        .fillna(
            0.0,
            subset=[
                "price_change_pct",
                "volume_zscore",
                "price_volatility_1h",
                "trade_intensity_1m",
                "vwap_deviation",
                "rsi_14",
                "macd_signal",
                "bollinger_position",
                "bid_ask_spread_pct",
            ],
        )
    )


# ═════════════════════════════════════════════════════════════════════════════
#  BRONZE LAYER — Raw Ingestion (unchanged)
# ═════════════════════════════════════════════════════════════════════════════


@dlt.table(
    name="bronze_historical",
    comment="Raw historical OHLCV data ingested from Volumes via Auto Loader",
    table_properties={
        "quality": "bronze",
        "delta.enableChangeDataFeed": "true",
    },
)
def bronze_historical():
    """Ingest historical CSV data using Auto Loader."""
    return (
        spark.readStream.format("cloudFiles")
        .option("cloudFiles.format", "csv")
        .option("header", "true")
        .option("inferSchema", "true")
        .load(HISTORICAL_SOURCE_PATH)
        .withColumn("_ingested_at", F.current_timestamp())
    )


@dlt.table(
    name="bronze_trades",
    comment="Raw financial trade data ingested from streaming landing zone via Auto Loader",
    table_properties={
        "quality": "bronze",
        "delta.enableChangeDataFeed": "true",
        "pipelines.autoOptimize.zOrderCols": "symbol,timestamp",
    },
)
def bronze_trades():
    """Ingest raw trade data using Auto Loader."""
    return (
        spark.readStream.format("cloudFiles")
        .option("cloudFiles.format", "json")
        .schema(TRADE_SCHEMA)
        .load(STREAMING_SOURCE_PATH)
        .withColumn("_ingested_at", F.current_timestamp())
        .withColumn("_source_file", F.col("_metadata.file_path"))
    )


# ═════════════════════════════════════════════════════════════════════════════
#  SILVER LAYER — Two independent paths
# ═════════════════════════════════════════════════════════════════════════════


@dlt.table(
    name="silver_historical",
    comment="Cleaned and enriched historical OHLCV data from AlphaVantage for ML training",
    table_properties={
        "quality": "silver",
        "delta.enableChangeDataFeed": "true",
    },
)
@dlt.expect_or_drop("valid_close", "price > 0")
@dlt.expect_or_drop("valid_symbol", "symbol IS NOT NULL AND symbol != ''")
@dlt.expect_or_fail("valid_timestamp", "timestamp IS NOT NULL")
@dlt.expect("valid_volume", "volume >= 0")
def silver_historical():
    """Clean and enrich Bronze historical OHLCV data for ML training.

    Preserves the full OHLCV columns and derives a deterministic trade_id.
    The 'price' column is set to 'close' so that Gold-layer features are
    computed identically to the streaming path.
    """
    bronze = dlt.read_stream("bronze_historical")

    cleaned = (
        bronze
        # Generate a deterministic trade_id from the natural key
        .withColumn(
            "trade_id",
            F.md5(F.concat_ws("_", F.col("symbol"), F.col("timestamp"), F.col("close"))),
        )
        .withColumn("price", F.col("close").cast("double"))
        .withColumn("volume", F.col("volume").cast("double"))
        .withColumn("timestamp", F.to_timestamp(F.col("timestamp")))
        .withColumn("exchange", F.lit("US"))
        .dropDuplicates(["trade_id"])
    )

    return _add_temporal_enrichment(cleaned)


@dlt.table(
    name="silver_trades",
    comment="Cleaned and enriched streaming trade data from Finnhub for live inference",
    table_properties={
        "quality": "silver",
        "delta.enableChangeDataFeed": "true",
    },
)
@dlt.expect_or_drop("valid_price", "price > 0")
@dlt.expect_or_drop("valid_symbol", "symbol IS NOT NULL AND symbol != ''")
@dlt.expect_or_fail("valid_timestamp", "timestamp IS NOT NULL")
@dlt.expect("valid_volume", "volume >= 0")
def silver_trades():
    """Clean and enrich Bronze streaming trade data for live inference.

    Reads only from bronze_trades (Finnhub). No unification with historical data.
    """
    bronze = dlt.read_stream("bronze_trades")

    cleaned = (
        bronze
        .dropDuplicates(["trade_id"])
        .withColumn("price", F.col("price").cast("double"))
        .withColumn("volume", F.col("volume").cast("double"))
        .withColumn("timestamp", F.to_timestamp(F.col("timestamp")))
    )

    return _add_temporal_enrichment(cleaned)


# ═════════════════════════════════════════════════════════════════════════════
#  GOLD LAYER — Two independent feature tables with identical output schemas
# ═════════════════════════════════════════════════════════════════════════════


@dlt.table(
    name="gold_historical_features",
    comment="Technical indicators from historical OHLCV data — used for ML model training",
    table_properties={
        "quality": "gold",
        "delta.enableChangeDataFeed": "true",
    },
)
def gold_historical_features():
    """Compute Gold-layer features from Silver historical (AlphaVantage) data.

    This table is the primary source for ML model training. Its output schema
    is identical to gold_trade_features so models trained here can score
    against live Finnhub data without schema mismatches.
    """
    silver = dlt.read("silver_historical")
    return _add_gold_features(silver)


@dlt.table(
    name="gold_trade_features",
    comment="Technical indicators from live streaming trades — used for inference and monitoring",
    table_properties={
        "quality": "gold",
        "delta.enableChangeDataFeed": "true",
    },
)
def gold_trade_features():
    """Compute Gold-layer features from Silver streaming (Finnhub) data.

    This table is used for live model inference and drift monitoring.
    Its output schema is identical to gold_historical_features.
    """
    silver = dlt.read("silver_trades")
    return _add_gold_features(silver)
