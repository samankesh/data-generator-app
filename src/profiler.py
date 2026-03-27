"""
Table profiler — analyzes an existing Unity Catalog table and generates
a ready-to-use generator config JSON.

Profiling strategy
------------------
1. Fetch column names and types from information_schema.columns (falls back
   to DESCRIBE TABLE for catalogs that don't expose information_schema).
2. Run a single aggregate SELECT for all numeric/boolean/timestamp columns
   (MIN, MAX, AVG, STDDEV, PERCENTILE_APPROX, null counts).
3. Run approx_count_distinct for all string columns in one query.
4. Run per-column GROUP BY for string columns with cardinality ≤ 200.
5. Infer the best-fit distribution for each column from the stats.
6. Emit a config dict in the same format as the hand-crafted JSON configs.

Execution path: DatabricksSession (serverless) → SQL warehouse fallback,
matching the pattern used throughout the rest of this codebase.
"""
from __future__ import annotations

import logging
import math
import os
import re
from datetime import datetime, timezone
from typing import Any, Optional

logger = logging.getLogger(__name__)

# Maximum rows fetched/sampled for profiling
DEFAULT_SAMPLE = 50_000

# String columns with more than this many distinct values → uuid distribution
UUID_CARDINALITY_RATIO = 0.9

# String columns with ≤ this many distinct values get a top-N GROUP BY query
CATEGORICAL_MAX_DISTINCT = 200

# Maximum categories written into the config
MAX_CATEGORIES = 50


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def profile_table(table: str, sample_size: int = DEFAULT_SAMPLE) -> dict:
    """
    Profile *table* and return a dict with keys:
      table, row_count, sampled_rows, columns, config, warnings
    """
    profiler = _Profiler()
    return profiler.run(table, sample_size)


# ---------------------------------------------------------------------------
# Internal profiler class
# ---------------------------------------------------------------------------


class _Profiler:
    def __init__(self) -> None:
        self._spark: Any = None
        self._wc: Any = None
        self._warehouse_id: Optional[str] = None
        self._mode: str = "pending"  # pending | spark | warehouse | unavailable

    # ------------------------------------------------------------------
    # Initialisation
    # ------------------------------------------------------------------

    def _init(self) -> None:
        if self._mode != "pending":
            return

        # Path 1: DatabricksSession serverless
        try:
            from databricks.connect import DatabricksSession

            builder = DatabricksSession.builder.serverless(True)
            host = os.environ.get("DATABRICKS_HOST", "")
            token = os.environ.get("DATABRICKS_TOKEN", "")
            if host:
                builder = builder.host(host)
            if token:
                builder = builder.token(token)
            self._spark = builder.getOrCreate()
            self._mode = "spark"
            logger.info("Profiler: using serverless DatabricksSession.")
            return
        except Exception as e1:
            logger.debug("Profiler: serverless session unavailable (%s)", e1)

        # Path 2: SDK warehouse
        try:
            from databricks.sdk import WorkspaceClient

            # The SDK raises "multiple auth methods" when both DATABRICKS_TOKEN (PAT)
            # and DATABRICKS_CLIENT_ID/SECRET (M2M) are present in env vars — even
            # if explicit credentials are passed. Temporarily unset M2M vars so the
            # SDK sees only the PAT, then restore them.
            saved_cid  = os.environ.pop("DATABRICKS_CLIENT_ID", None)
            saved_csec = os.environ.pop("DATABRICKS_CLIENT_SECRET", None)
            try:
                self._wc = WorkspaceClient()
            finally:
                if saved_cid  is not None: os.environ["DATABRICKS_CLIENT_ID"]     = saved_cid
                if saved_csec is not None: os.environ["DATABRICKS_CLIENT_SECRET"] = saved_csec
            warehouses = list(self._wc.warehouses.list())
            # State may be an enum or a string depending on SDK version — compare as string
            running = [w for w in warehouses if str(w.state).upper() in ("RUNNING", "ENDPOINTINFOSTATE.RUNNING")]
            wh = running[0] if running else (warehouses[0] if warehouses else None)
            if wh is None:
                raise RuntimeError("No SQL warehouses found.")
            self._warehouse_id = wh.id
            self._mode = "warehouse"
            logger.info("Profiler: using SQL warehouse %s.", wh.name)
            return
        except Exception as e2:
            logger.warning("Profiler: warehouse unavailable (%s)", e2)

        self._mode = "unavailable"
        raise RuntimeError(
            "No Databricks execution path available. "
            "Set DATABRICKS_HOST / DATABRICKS_TOKEN or run inside Databricks."
        )

    # ------------------------------------------------------------------
    # Main run
    # ------------------------------------------------------------------

    def run(self, table: str, sample_size: int) -> dict:
        self._init()

        quoted = _quote_table(table)
        warnings: list[str] = []

        # 1. Schema
        schema = self._get_schema(table)
        if not schema:
            raise ValueError(f"No columns found for table {table!r}. Check the name.")

        active = [c for c in schema if not c["skip"]]
        skipped = [c for c in schema if c["skip"]]
        if skipped:
            warnings.append(
                f"Skipped {len(skipped)} unsupported column(s): "
                + ", ".join(f"{c['name']} ({c['db_type']})" for c in skipped)
            )

        # 2. Row count (approx)
        row_count = self._get_row_count(quoted)
        sampled = min(sample_size, row_count) if row_count else sample_size

        # 3. Aggregate stats for numeric / boolean / timestamp columns
        col_stats: dict[str, dict] = {}

        numeric_cols  = [c for c in active if c["gen_type"] in ("int", "float")]
        bool_cols     = [c for c in active if c["gen_type"] == "boolean"]
        ts_cols       = [c for c in active if c["gen_type"] == "timestamp"]
        string_cols   = [c for c in active if c["gen_type"] == "string"]

        if numeric_cols or bool_cols or ts_cols:
            agg_stats = self._aggregate_stats(
                quoted, numeric_cols, bool_cols, ts_cols, sampled
            )
            col_stats.update(agg_stats)

        # 4. String cardinality in one shot
        if string_cols:
            card = self._string_cardinality(quoted, string_cols, sampled)
            for col in string_cols:
                col_stats.setdefault(col["name"], {}).update(card.get(col["name"], {}))

        # 5. Top-N categories for low-cardinality strings
        for col in string_cols:
            distinct = col_stats.get(col["name"], {}).get("distinct_count", 999_999)
            if distinct <= CATEGORICAL_MAX_DISTINCT:
                top = self._top_categories(quoted, col["name"], sampled)
                col_stats[col["name"]]["top_categories"] = top

        # 6. Build column profiles + infer distributions
        columns = []
        for col in schema:
            name = col["name"]
            stats = col_stats.get(name, {})
            if col["skip"]:
                columns.append({
                    "name": name,
                    "databricks_type": col["db_type"],
                    "generator_type": None,
                    "distribution": None,
                    "stats": {},
                    "skipped": True,
                    "skip_reason": col.get("skip_reason", "unsupported type"),
                })
                continue

            dist = _infer_distribution(col, stats, sampled)
            columns.append({
                "name": name,
                "databricks_type": col["db_type"],
                "generator_type": col["gen_type"],
                "distribution": dist,
                "stats": stats,
                "skipped": False,
            })

        # 7. Build generator config
        config = _build_config(table, columns)

        return {
            "table": table,
            "row_count": row_count,
            "sampled_rows": sampled,
            "columns": columns,
            "config": config,
            "warnings": warnings,
        }

    # ------------------------------------------------------------------
    # Schema discovery
    # ------------------------------------------------------------------

    def _get_schema(self, table: str) -> list[dict]:
        """
        Try information_schema.columns first (UC), fall back to DESCRIBE TABLE.
        Returns list of {name, db_type, gen_type, skip, skip_reason}.
        """
        parts = table.split(".")
        if len(parts) == 3:
            catalog, schema_name, table_name = parts
            sql = (
                f"SELECT column_name, data_type "
                f"FROM `{catalog}`.information_schema.columns "
                f"WHERE table_schema = '{schema_name}' "
                f"  AND table_name   = '{table_name}' "
                f"ORDER BY ordinal_position"
            )
            try:
                rows = self._exec_rows(sql)
                return [_parse_column(r[0], r[1]) for r in rows]
            except Exception as exc:
                logger.debug("information_schema unavailable (%s) — using DESCRIBE TABLE.", exc)

        # Fallback: DESCRIBE TABLE
        quoted = _quote_table(table)
        rows = self._exec_rows(f"DESCRIBE TABLE {quoted}")
        result = []
        for row in rows:
            name = str(row[0]).strip()
            dtype = str(row[1]).strip()
            if not name or name.startswith("#") or name.startswith("Part"):
                break
            result.append(_parse_column(name, dtype))
        return result

    # ------------------------------------------------------------------
    # Row count
    # ------------------------------------------------------------------

    def _get_row_count(self, quoted: str) -> int:
        try:
            rows = self._exec_rows(f"SELECT COUNT(*) FROM {quoted}")
            return int(rows[0][0]) if rows else 0
        except Exception as exc:
            logger.warning("Could not get row count: %s", exc)
            return 0

    # ------------------------------------------------------------------
    # Aggregate stats
    # ------------------------------------------------------------------

    def _aggregate_stats(
        self,
        quoted: str,
        numeric_cols: list,
        bool_cols: list,
        ts_cols: list,
        sample_size: int,
    ) -> dict[str, dict]:
        """Single SELECT with all aggregate expressions."""
        exprs: list[str] = ["COUNT(*) AS _total"]
        alias_map: dict[str, tuple[str, str]] = {}  # alias → (col_name, stat)

        for col in numeric_cols:
            n = col["name"]
            a = _safe_alias(n)
            exprs += [
                f"COUNT(`{n}`) AS {a}__cnt",
                f"MIN(`{n}`) AS {a}__min",
                f"MAX(`{n}`) AS {a}__max",
                f"AVG(`{n}`) AS {a}__mean",
                f"STDDEV(`{n}`) AS {a}__std",
                f"PERCENTILE_APPROX(`{n}`, 0.25) AS {a}__p25",
                f"PERCENTILE_APPROX(`{n}`, 0.50) AS {a}__p50",
                f"PERCENTILE_APPROX(`{n}`, 0.75) AS {a}__p75",
                f"PERCENTILE_APPROX(`{n}`, 0.95) AS {a}__p95",
            ]
            for stat in ("cnt", "min", "max", "mean", "std", "p25", "p50", "p75", "p95"):
                alias_map[f"{a}__{stat}"] = (n, stat)

        for col in bool_cols:
            n = col["name"]
            a = _safe_alias(n)
            exprs += [
                f"COUNT(`{n}`) AS {a}__cnt",
                f"SUM(CASE WHEN `{n}` THEN 1 ELSE 0 END) AS {a}__true_cnt",
            ]
            alias_map[f"{a}__cnt"]      = (n, "cnt")
            alias_map[f"{a}__true_cnt"] = (n, "true_cnt")

        for col in ts_cols:
            n = col["name"]
            a = _safe_alias(n)
            base_type = col["db_type"].split("(")[0].strip().lower()
            if base_type == "date":
                # DATE cannot be CAST to BIGINT; UNIX_DATE returns integer days
                # since epoch — multiply by 86400 to convert to seconds.
                min_expr = f"UNIX_DATE(MIN(`{n}`)) * 86400"
                max_expr = f"UNIX_DATE(MAX(`{n}`)) * 86400"
            else:
                # TIMESTAMP / TIMESTAMP_NTZ: UNIX_TIMESTAMP returns seconds
                min_expr = f"UNIX_TIMESTAMP(MIN(`{n}`))"
                max_expr = f"UNIX_TIMESTAMP(MAX(`{n}`))"
            exprs += [
                f"COUNT(`{n}`) AS {a}__cnt",
                f"{min_expr} AS {a}__min_epoch",
                f"{max_expr} AS {a}__max_epoch",
            ]
            alias_map[f"{a}__cnt"]       = (n, "cnt")
            alias_map[f"{a}__min_epoch"] = (n, "min_epoch")
            alias_map[f"{a}__max_epoch"] = (n, "max_epoch")

        sql = (
            f"SELECT {', '.join(exprs)} "
            f"FROM (SELECT * FROM {quoted} LIMIT {sample_size}) _s"
        )
        rows = self._exec_rows(sql)
        if not rows:
            return {}

        # The query returns one row; column order matches exprs
        all_exprs_ordered = ["_total"] + [
            e.split(" AS ")[-1].strip() for e in exprs if " AS " in e
        ]
        row = rows[0]
        result: dict[str, dict] = {}
        for i, alias in enumerate(all_exprs_ordered):
            if alias == "_total":
                continue
            if alias not in alias_map:
                continue
            col_name, stat = alias_map[alias]
            val = row[i] if i < len(row) else None
            result.setdefault(col_name, {})[stat] = _safe_float(val)

        return result

    # ------------------------------------------------------------------
    # String stats
    # ------------------------------------------------------------------

    def _string_cardinality(
        self, quoted: str, string_cols: list, sample_size: int
    ) -> dict[str, dict]:
        """approx_count_distinct for all string columns in one query."""
        exprs = []
        aliases = []
        for col in string_cols:
            n = col["name"]
            a = _safe_alias(n)
            exprs.append(f"approx_count_distinct(`{n}`) AS {a}__dist")
            aliases.append((n, f"{a}__dist"))

        sql = (
            f"SELECT {', '.join(exprs)} "
            f"FROM (SELECT {', '.join('`' + c['name'] + '`' for c in string_cols)} "
            f"FROM {quoted} LIMIT {sample_size}) _s"
        )
        rows = self._exec_rows(sql)
        if not rows:
            return {}

        row = rows[0]
        result: dict[str, dict] = {}
        for i, (col_name, _alias) in enumerate(aliases):
            result[col_name] = {"distinct_count": int(row[i]) if row[i] is not None else 0}
        return result

    def _top_categories(
        self, quoted: str, col_name: str, sample_size: int
    ) -> list[dict]:
        """Return top-N [{value, count}] for a low-cardinality string column."""
        sql = (
            f"SELECT `{col_name}`, COUNT(*) AS cnt "
            f"FROM (SELECT `{col_name}` FROM {quoted} LIMIT {sample_size}) _s "
            f"GROUP BY `{col_name}` "
            f"ORDER BY cnt DESC "
            f"LIMIT {MAX_CATEGORIES}"
        )
        rows = self._exec_rows(sql)
        return [{"value": str(r[0]), "count": int(r[1])} for r in rows if r[0] is not None]

    # ------------------------------------------------------------------
    # SQL execution helpers
    # ------------------------------------------------------------------

    def _exec_rows(self, sql: str) -> list[list]:
        """Execute a SQL statement and return rows as list-of-lists."""
        if self._mode == "spark":
            return self._exec_spark(sql)
        if self._mode == "warehouse":
            return self._exec_warehouse(sql)
        raise RuntimeError(f"No execution path available (mode={self._mode!r})")

    def _exec_spark(self, sql: str) -> list[list]:
        pdf = self._spark.sql(sql).toPandas()
        return pdf.values.tolist()

    def _exec_warehouse(self, sql: str) -> list[list]:
        from databricks.sdk.service.sql import StatementState

        resp = self._wc.statement_execution.execute_statement(
            warehouse_id=self._warehouse_id,
            statement=sql,
            wait_timeout="50s",  # API max is 50s; use 0s to disable and poll manually
        )
        state = resp.status.state
        if state not in (StatementState.SUCCEEDED,):
            err = resp.status.error
            raise RuntimeError(
                f"SQL [{state}]: "
                f"{err.error_code if err else '?'} — {err.message if err else sql[:120]}"
            )
        return [list(r) for r in (resp.result.data_array or [])]


# ---------------------------------------------------------------------------
# Distribution inference
# ---------------------------------------------------------------------------


def _infer_distribution(col: dict, stats: dict, sample_size: int) -> dict:
    gen_type = col["gen_type"]

    if gen_type in ("int", "float"):
        return _infer_numeric(col, stats, sample_size)
    if gen_type == "boolean":
        return _infer_boolean(stats)
    if gen_type == "string":
        return _infer_string(stats, sample_size)
    if gen_type == "timestamp":
        return _infer_timestamp(stats, sample_size)

    return {"type": "constant", "params": {"value": None}}


def _infer_numeric(col: dict, stats: dict, sample_size: int) -> dict:
    mean  = stats.get("mean") or 0.0
    std   = stats.get("std")  or 0.0
    min_v = stats.get("min")  or 0.0
    max_v = stats.get("max")  or 1.0
    p25   = stats.get("p25")  or mean
    p50   = stats.get("p50")  or mean
    p75   = stats.get("p75")  or mean

    # Integer column with high cardinality → treat as UUID-like ID
    if col["gen_type"] == "int":
        cnt = stats.get("cnt") or sample_size
        if cnt > 0 and (max_v - min_v) <= cnt * 1.1 and std > 0:
            # Looks like a sequential ID — use uuid
            distinct_ratio = (max_v - min_v) / max(cnt, 1)
            if 0.8 < distinct_ratio < 1.2:
                return {"type": "uuid", "params": {}}

    range_v = max_v - min_v
    if range_v <= 0 or std <= 0:
        # Constant or near-constant
        return {"type": "constant", "params": {"value": round(mean, 6)}}

    # Pearson's second skewness coefficient
    pearson_skew = (mean - p50) / max(std, 1e-9)

    # Uniformity check: IQR ≈ half the range for a uniform distribution
    iqr = p75 - p25
    expected_iqr_uniform = range_v * 0.5
    uniformity_score = abs(iqr / max(expected_iqr_uniform, 1e-9) - 1.0)
    if uniformity_score < 0.15 and abs(pearson_skew) < 0.3:
        return {
            "type": "uniform",
            "params": {"min": _r(min_v), "max": _r(max_v)},
        }

    # Exponential check: heavily right-skewed, min ≈ 0
    if pearson_skew > 1.0 and min_v >= 0 and mean > 0:
        return {"type": "exponential", "params": {"scale": _r(mean)}}

    # Lognormal check: right-skewed, strictly positive
    if pearson_skew > 0.4 and mean > 0 and min_v >= 0:
        try:
            cv2 = (std / mean) ** 2
            sigma2 = math.log(1 + cv2)
            sigma = math.sqrt(sigma2)
            mu = math.log(mean) - sigma2 / 2.0
            if 0.05 < sigma < 4.0:
                return {
                    "type": "lognormal",
                    "params": {
                        "mean": _r(mu),
                        "sigma": _r(sigma),
                        "shift": _r(min_v),
                    },
                }
        except (ValueError, ZeroDivisionError):
            pass

    # Default: normal
    return {"type": "normal", "params": {"mean": _r(mean), "std": _r(max(std, 0.001))}}


def _infer_boolean(stats: dict) -> dict:
    cnt      = stats.get("cnt") or 1
    true_cnt = stats.get("true_cnt") or 0
    p = true_cnt / max(cnt, 1)
    return {"type": "bernoulli", "params": {"p": round(p, 4)}}


def _infer_string(stats: dict, sample_size: int) -> dict:
    distinct = stats.get("distinct_count", 0)
    top      = stats.get("top_categories", [])

    ratio = distinct / max(sample_size, 1)
    if ratio > UUID_CARDINALITY_RATIO or not top:
        return {"type": "uuid", "params": {}}

    categories = [c["value"] for c in top]
    counts     = [c["count"] for c in top]
    total      = sum(counts) or 1
    weights    = [round(c / total * 100, 1) for c in counts]
    return {
        "type": "categorical",
        "params": {"categories": categories, "weights": weights},
    }


def _infer_timestamp(stats: dict, sample_size: int) -> dict:
    min_epoch = stats.get("min_epoch")
    max_epoch = stats.get("max_epoch")
    cnt       = stats.get("cnt") or sample_size

    now_epoch = datetime.now(timezone.utc).timestamp()

    if min_epoch is None:
        return {
            "type": "timestamp_sequence",
            "params": {"start_offset_seconds": 3600, "freq_seconds": 1, "jitter_seconds": 0.1},
        }

    range_secs = (max_epoch - min_epoch) if max_epoch else 3600
    freq_secs  = range_secs / max(cnt - 1, 1)
    offset     = max(0.0, now_epoch - min_epoch)
    jitter     = max(0.0, freq_secs * 0.05)

    return {
        "type": "timestamp_sequence",
        "params": {
            "start_offset_seconds": round(offset),
            "freq_seconds": round(max(freq_secs, 0.001), 3),
            "jitter_seconds": round(jitter, 3),
        },
    }


# ---------------------------------------------------------------------------
# Config builder
# ---------------------------------------------------------------------------


def _build_config(table: str, columns: list[dict]) -> dict:
    fields = []
    output_fields = []

    for col in columns:
        if col["skipped"] or col["distribution"] is None:
            continue
        fields.append({
            "name":         col["name"],
            "type":         col["generator_type"],
            "distribution": col["distribution"],
        })
        output_fields.append(col["name"])

    # Derive a safe config name from the table name
    name = re.sub(r"[^a-zA-Z0-9_]", "_", table.split(".")[-1])

    return {
        "name":          name,
        "description":   f"Auto-profiled from {table}",
        "fields":        fields,
        "transforms":    [],
        "output_fields": output_fields,
    }


# ---------------------------------------------------------------------------
# Type parsing helpers
# ---------------------------------------------------------------------------


_NUMERIC_INT_TYPES = {
    "bigint", "int", "integer", "smallint", "tinyint", "long", "short", "byte",
}
_NUMERIC_FLOAT_TYPES = {
    "double", "float", "real",
}
_BOOL_TYPES = {"boolean", "bool"}
_TS_TYPES   = {"timestamp", "timestamp_ntz", "date"}


def _parse_column(name: str, db_type: str) -> dict:
    """Map a Databricks column type to a generator type."""
    base = db_type.split("(")[0].split("<")[0].strip().lower()

    skip_reason = ""
    if base in _NUMERIC_INT_TYPES:
        gen_type = "int"
    elif base in _NUMERIC_FLOAT_TYPES or base == "decimal":
        gen_type = "float"
    elif base in _BOOL_TYPES:
        gen_type = "boolean"
    elif base in ("string", "varchar", "char", "text"):
        gen_type = "string"
    elif base in _TS_TYPES:
        gen_type = "timestamp"
    else:
        gen_type = None
        skip_reason = f"unsupported type '{db_type}'"

    return {
        "name":        name,
        "db_type":     db_type,
        "gen_type":    gen_type,
        "skip":        gen_type is None,
        "skip_reason": skip_reason,
    }


# ---------------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------------


def _quote_table(table: str) -> str:
    return ".".join(f"`{p}`" for p in table.split("."))


def _safe_alias(name: str) -> str:
    """SQL-safe alias from a column name."""
    return re.sub(r"[^a-zA-Z0-9]", "_", name)


def _safe_float(val: Any) -> Optional[float]:
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _r(v: float, decimals: int = 4) -> float:
    """Round to a reasonable precision for config readability."""
    return round(v, decimals)
