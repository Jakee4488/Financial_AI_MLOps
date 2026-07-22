# Databricks notebook source
# MAGIC %md
# MAGIC # Silver Transform — Two Independent Paths
# MAGIC
# MAGIC Applies data quality expectations, deduplication, type casting,
# MAGIC and temporal enrichment to produce separate Silver layers for
# MAGIC historical (ML training) and streaming (live inference) data.

import dlt
from pyspark.sql import functions as F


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
        # Session type (US market hours in UTC: ~14:00 - 21:00)
        .withColumn(
            "session_type",
            F.when(
                (F.hour(F.col("timestamp")) >= 14) & (F.hour(F.col("timestamp")) < 21),
                "regular",
            )
            .when(F.hour(F.col("timestamp")) < 14, "pre_market")
            .otherwise("after_hours"),
        )
        # Trade type classification
        .withColumn(
            "trade_type",
            F.when(F.col("volume") >= 10000, "block")
            .when(F.col("volume") >= 100, "standard")
            .otherwise("odd_lot"),
        )
        # Fill nulls
        .fillna({"volume": 0.0, "exchange": "US"})
        .withColumn("_processed_at", F.current_timestamp())
    )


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
