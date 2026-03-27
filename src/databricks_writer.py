"""
Delta table writer.

Attempts to use Databricks Connect (SparkSession) when available.
Falls back to a no-op / CSV stub for local development without a cluster.
"""

from __future__ import annotations

import logging
import os
from typing import Optional

import pandas as pd

logger = logging.getLogger(__name__)

_spark: Optional[object] = None
_writer_mode: str = "pending"  # pending | spark | stub


def _init_spark() -> None:
    global _spark, _writer_mode
    if _writer_mode != "pending":
        return
    try:
        from databricks.connect import DatabricksSession

        _spark = DatabricksSession.builder.getOrCreate()
        _writer_mode = "spark"
        logger.info("Databricks Connect SparkSession initialised.")
    except Exception as exc:
        logger.warning("Databricks Connect unavailable (%s). Using stub writer.", exc)
        _writer_mode = "stub"


def write_to_delta(df: pd.DataFrame, table: str) -> int:
    """
    Write a pandas DataFrame to *table* (catalog.schema.table) in append mode.

    Returns the number of rows written.
    """
    _init_spark()

    if _writer_mode == "spark":
        return _write_spark(df, table)
    return _write_stub(df, table)


def _write_spark(df: pd.DataFrame, table: str) -> int:
    sdf = _spark.createDataFrame(df)  # type: ignore[union-attr]
    sdf.write.format("delta").mode("append").option("mergeSchema", "true").saveAsTable(table)
    logger.info("Wrote %d rows to %s via Spark.", len(df), table)
    return len(df)


def _write_stub(df: pd.DataFrame, table: str) -> int:
    """Local-dev fallback: log intent but do not write."""
    logger.info(
        "STUB write: %d rows would be written to %s. Columns: %s",
        len(df),
        table,
        list(df.columns),
    )
    return len(df)
