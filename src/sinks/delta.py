"""Delta table sink.

Write strategy (tried in order):
  1. DatabricksSession serverless — the correct path inside Databricks Apps.
     Uses DATABRICKS_HOST / DATABRICKS_TOKEN from the app environment.
  2. SDK Statement Execution via SQL warehouse — fallback when serverless
     isn't available; discovers any running warehouse automatically.
  3. Raises a RuntimeError so the job surfaces a real error instead of
     silently discarding data.
"""
from __future__ import annotations

import logging
import os
from typing import Any, Optional

import pandas as pd

from src.sinks.base import BaseSink

logger = logging.getLogger(__name__)

# Max rows per INSERT VALUES statement (warehouse limit guard)
_INSERT_CHUNK = 500


class DeltaSink(BaseSink):

    def __init__(self, table: str) -> None:
        self.table = table
        self._mode: str = "pending"      # pending | spark | warehouse | error
        self._spark: Any = None
        self._wc: Any = None
        self._warehouse_id: Optional[str] = None

    # ------------------------------------------------------------------
    # Initialisation — lazy, called on first write
    # ------------------------------------------------------------------

    def _init(self) -> None:
        if self._mode != "pending":
            return

        # --- Path 1: DatabricksSession with serverless ---
        try:
            from databricks.connect import DatabricksSession

            host  = os.environ.get("DATABRICKS_HOST", "")
            token = os.environ.get("DATABRICKS_TOKEN", "")

            builder = DatabricksSession.builder.serverless(True)
            if host:
                builder = builder.host(host)
            if token:
                builder = builder.token(token)

            self._spark = builder.getOrCreate()
            self._mode  = "spark"
            logger.info("DeltaSink: serverless DatabricksSession ready → %s", self.table)
            return

        except Exception as exc:
            logger.warning(
                "DeltaSink: serverless DatabricksSession failed (%s). "
                "Falling back to SQL warehouse.",
                exc,
            )

        # --- Path 2: SDK Statement Execution via SQL warehouse ---
        try:
            from databricks.sdk import WorkspaceClient

            # Temporarily remove M2M credentials so the SDK doesn't complain about
            # "multiple auth methods" when both DATABRICKS_TOKEN (PAT) and
            # DATABRICKS_CLIENT_ID/SECRET (M2M) are present in the environment.
            saved_cid  = os.environ.pop("DATABRICKS_CLIENT_ID", None)
            saved_csec = os.environ.pop("DATABRICKS_CLIENT_SECRET", None)
            try:
                self._wc = WorkspaceClient()
                warehouses = list(self._wc.warehouses.list())
            finally:
                if saved_cid  is not None: os.environ["DATABRICKS_CLIENT_ID"]     = saved_cid
                if saved_csec is not None: os.environ["DATABRICKS_CLIENT_SECRET"] = saved_csec

            # Compare state as string — EndpointInfoState location changed across SDK versions
            running = [wh for wh in warehouses if str(wh.state).upper() in ("RUNNING", "ENDPOINTINFOSTATE.RUNNING")]
            chosen = running[0] if running else (warehouses[0] if warehouses else None)
            if chosen is None:
                raise RuntimeError("No SQL warehouses found in workspace.")

            self._warehouse_id = chosen.id
            self._mode = "warehouse"
            logger.info(
                "DeltaSink: using SQL warehouse %s (%s) → %s",
                chosen.name, self._warehouse_id, self.table,
            )
            return

        except Exception as exc2:
            logger.error(
                "DeltaSink: warehouse fallback also failed (%s). "
                "Data will NOT be written to %s.",
                exc2, self.table,
            )
            self._mode = "error"

    # ------------------------------------------------------------------
    # Write
    # ------------------------------------------------------------------

    def write(self, df: pd.DataFrame, batch_num: int) -> int:
        self._init()

        if self._mode == "spark":
            return self._write_spark(df)
        if self._mode == "warehouse":
            return self._write_warehouse(df)

        # mode == "error" — surface a real failure
        raise RuntimeError(
            f"DeltaSink: no write path available for {self.table}. "
            "Check that serverless compute is enabled or a SQL warehouse is running."
        )

    # ------------------------------------------------------------------
    # Spark path
    # ------------------------------------------------------------------

    def _write_spark(self, df: pd.DataFrame) -> int:
        sdf = self._spark.createDataFrame(df)
        (
            sdf.write
            .format("delta")
            .mode("append")
            .option("mergeSchema", "true")
            .saveAsTable(self._quoted_table)
        )
        logger.info("DeltaSink[spark]: wrote %d rows → %s", len(df), self.table)
        return len(df)

    # ------------------------------------------------------------------
    # SQL warehouse path
    # ------------------------------------------------------------------

    def _write_warehouse(self, df: pd.DataFrame) -> int:
        from databricks.sdk.service.sql import StatementState

        df = df.copy()
        # Coerce timestamps to ISO strings for SQL literals
        for col in df.select_dtypes(include=["datetime64[ns]", "datetime64[ns, UTC]"]).columns:
            df[col] = df[col].astype(str)
        # Replace pandas NA/NaT with None
        df = df.where(df.notna(), other=None)

        self._ensure_table(df)

        cols_sql = ", ".join(f"`{c}`" for c in df.columns)
        records  = df.to_dict(orient="records")
        written  = 0

        for i in range(0, len(records), _INSERT_CHUNK):
            chunk = records[i : i + _INSERT_CHUNK]
            rows_sql = ", ".join(
                "(" + ", ".join(self._sql_literal(v) for v in row.values()) + ")"
                for row in chunk
            )
            stmt = f"INSERT INTO {self._quoted_table} ({cols_sql}) VALUES {rows_sql}"
            self._exec(stmt)
            written += len(chunk)

        logger.info("DeltaSink[warehouse]: wrote %d rows → %s", written, self.table)
        return written

    def _ensure_table(self, df: pd.DataFrame) -> None:
        """CREATE TABLE IF NOT EXISTS with schema inferred from the DataFrame."""
        _DTYPE_MAP = {
            "int8": "TINYINT", "int16": "SMALLINT", "int32": "INT",
            "int64": "BIGINT", "Int8": "TINYINT", "Int16": "SMALLINT",
            "Int32": "INT", "Int64": "BIGINT",
            "float32": "FLOAT", "float64": "DOUBLE",
            "bool": "BOOLEAN",
        }
        cols = ", ".join(
            f"`{col}` {_DTYPE_MAP.get(str(dtype), 'STRING')}"
            for col, dtype in df.dtypes.items()
        )
        ddl = f"CREATE TABLE IF NOT EXISTS {self._quoted_table} ({cols}) USING DELTA"
        self._exec(ddl)

    def _exec(self, statement: str) -> None:
        from databricks.sdk.service.sql import StatementState

        resp = self._wc.statement_execution.execute_statement(
            warehouse_id=self._warehouse_id,
            statement=statement,
            wait_timeout="50s",
        )
        state = resp.status.state
        if state in (StatementState.FAILED, StatementState.CANCELED, StatementState.CLOSED):
            err = resp.status.error
            raise RuntimeError(
                f"SQL warehouse statement failed [{state}]: "
                f"{err.error_code if err else 'unknown'} — {err.message if err else ''}"
            )

    @staticmethod
    def _sql_literal(value: Any) -> str:
        if value is None:
            return "NULL"
        if isinstance(value, bool):
            return "TRUE" if value else "FALSE"
        if isinstance(value, (int, float)):
            return str(value)
        return "'" + str(value).replace("'", "''") + "'"

    # ------------------------------------------------------------------

    @property
    def _quoted_table(self) -> str:
        """Backtick-quote each part of catalog.schema.table for Spark SQL.

        Required when any part contains hyphens or other characters that are
        not valid in unquoted SQL identifiers (e.g. 'sk-demo-domain').
        """
        return ".".join(f"`{part}`" for part in self.table.split("."))

    @property
    def label(self) -> str:
        return self.table
