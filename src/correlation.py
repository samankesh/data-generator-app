"""
Correlation resolver — reads recent values from source job sinks and computes
correlated field values for the four supported correlation types:

  shared_pool  — sample values from the source field's distinct value pool (FK integrity)
  statistical  — generate values with approximate Pearson correlation to the source field
  time_signal  — scale this job's rows_per_batch by the source job's throughput ratio
  causal       — row-aligned: use source field values directly (parent-child dependency)

Sink read-back is the authoritative source of truth (not in-memory buffers), so
correlations survive restarts and reflect the actual data written to the sink.

ZeroMQ sinks cannot be used as correlation sources (streaming-only, no read-back).
"""
from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING, Optional

import numpy as np
import pandas as pd

if TYPE_CHECKING:
    from src.models import FieldBinding, GenerationJob

logger = logging.getLogger(__name__)

# Shared-pool cache: (job_id, field) → (values array, batch_num_at_refresh)
_pool_cache: dict[tuple[str, str], tuple[np.ndarray, int]] = {}
POOL_REFRESH_BATCHES = 10


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def resolve_bindings(
    job: "GenerationJob",
    n_rows: int,
) -> tuple[dict[str, np.ndarray], int]:
    """
    Resolve all correlation bindings on a job before a batch is generated.

    Returns:
        resolved_fields  — field_name → pre-resolved values array
        effective_n_rows — possibly adjusted row count (time_signal may change it)
    """
    from src.scheduler import get_job  # local import to avoid circular dependency

    resolved: dict[str, np.ndarray] = {}
    effective_n_rows = n_rows

    for field_name, binding in job.bindings.items():
        source_job = get_job(binding.source_job_id)
        if source_job is None:
            logger.warning(
                "Binding on %s.%s: source job %s not found — skipping.",
                job.id, field_name, binding.source_job_id,
            )
            continue

        try:
            ctype = binding.correlation_type
            if ctype == "time_signal":
                effective_n_rows = _resolve_time_signal(
                    job, source_job, effective_n_rows, binding.params
                )
            elif ctype == "shared_pool":
                resolved[field_name] = _resolve_shared_pool(
                    source_job, binding.source_field,
                    effective_n_rows, job.batches_completed, binding.params,
                )
            elif ctype == "statistical":
                resolved[field_name] = _resolve_statistical(
                    source_job, binding.source_field, effective_n_rows, binding.params
                )
            elif ctype == "causal":
                resolved[field_name] = _resolve_causal(
                    source_job, binding.source_field, effective_n_rows, binding.params
                )
            else:
                logger.warning(
                    "Unknown correlation_type %r for field %s on job %s",
                    ctype, field_name, job.id,
                )
        except Exception as exc:
            logger.warning(
                "Binding %s.%s (%s) failed: %s — field will generate independently.",
                job.id, field_name, binding.correlation_type, exc,
            )

    return resolved, effective_n_rows


# ---------------------------------------------------------------------------
# shared_pool
# ---------------------------------------------------------------------------


def _resolve_shared_pool(
    source_job: "GenerationJob",
    source_field: str,
    n_rows: int,
    batch_num: int,
    params: dict,
) -> np.ndarray:
    """Sample from a cached pool of distinct values from the source job's recent sink output."""
    pool_size = int(params.get("pool_size", 1000))
    refresh_every = int(params.get("refresh_interval_batches", POOL_REFRESH_BATCHES))

    cache_key = (source_job.id, source_field)
    cached = _pool_cache.get(cache_key)
    if cached is None or (batch_num - cached[1]) >= refresh_every:
        raw = _read_field_values(source_job, source_field, pool_size)
        if raw is None or len(raw) == 0:
            raise ValueError(
                f"shared_pool: no data found in {source_job.sink.type} sink "
                f"for job {source_job.id} field '{source_field}'"
            )
        pool = np.unique(raw)  # distinct values
        _pool_cache[cache_key] = (pool, batch_num)
    else:
        pool = cached[0]

    rng = np.random.default_rng()
    return rng.choice(pool, size=n_rows, replace=True)


# ---------------------------------------------------------------------------
# statistical
# ---------------------------------------------------------------------------


def _resolve_statistical(
    source_job: "GenerationJob",
    source_field: str,
    n_rows: int,
    params: dict,
) -> np.ndarray:
    """
    Generate values with approximate Pearson correlation to the source field.

    Uses a Gaussian copula approach:
        result = coeff * Z_src + sqrt(1 - coeff²) * Z_noise
    then rescaled to match the source field's mean/std.
    """
    coefficient = float(params.get("coefficient", 0.8))
    coefficient = max(-1.0, min(1.0, coefficient))

    source_vals = _read_field_values(source_job, source_field, n_rows, as_numeric=True)
    if source_vals is None or len(source_vals) == 0:
        raise ValueError(
            f"statistical: no numeric data for job {source_job.id} field '{source_field}'"
        )

    rng = np.random.default_rng()

    # Pad or trim to exactly n_rows
    if len(source_vals) < n_rows:
        source_vals = rng.choice(source_vals, size=n_rows, replace=True)
    else:
        source_vals = source_vals[:n_rows]

    source_vals = source_vals.astype(float)
    src_mean = float(np.nanmean(source_vals))
    src_std = float(np.nanstd(source_vals)) or 1.0

    # Standardize source values
    z_src = (source_vals - src_mean) / src_std

    # Independent noise
    z_noise = rng.standard_normal(n_rows)

    # Gaussian copula mix — gives Pearson ≈ coefficient
    z_mixed = coefficient * z_src + np.sqrt(max(0.0, 1.0 - coefficient ** 2)) * z_noise

    # Rescale back to source distribution's scale
    return z_mixed * src_std + src_mean


# ---------------------------------------------------------------------------
# time_signal
# ---------------------------------------------------------------------------


def _resolve_time_signal(
    job: "GenerationJob",
    source_job: "GenerationJob",
    n_rows: int,
    params: dict,
) -> int:
    """
    Scale n_rows proportionally to the source job's configured throughput.

    The throughput ratio is computed from in-memory job state (no sink query needed),
    making this correlation type fast and always available regardless of sink type.
    """
    baseline = float(params.get("baseline_rows_per_min", 0.0))
    min_mult = float(params.get("min_multiplier", 0.1))
    max_mult = float(params.get("max_multiplier", 10.0))

    # Source job's configured throughput in rows/min
    source_rows_per_min = (
        source_job.rows_per_batch / max(source_job.interval_seconds, 1)
    ) * 60.0

    if baseline <= 0:
        # Auto-baseline: treat source's configured rate as the 1× reference point
        baseline = source_rows_per_min

    multiplier = source_rows_per_min / max(baseline, 1.0)
    multiplier = max(min_mult, min(max_mult, multiplier))

    effective = max(1, int(round(n_rows * multiplier)))
    logger.debug(
        "time_signal: source=%s rows/min=%.1f baseline=%.1f mult=%.2f n_rows %d→%d",
        source_job.id, source_rows_per_min, baseline, multiplier, n_rows, effective,
    )
    return effective


# ---------------------------------------------------------------------------
# causal
# ---------------------------------------------------------------------------


def _resolve_causal(
    source_job: "GenerationJob",
    source_field: str,
    n_rows: int,
    params: dict,
) -> np.ndarray:
    """
    Row-aligned dependency: this field receives values sampled from the source
    field's recent output (parent → child row relationship).
    """
    lookback = int(params.get("lookback_rows", 1000))
    source_vals = _read_field_values(source_job, source_field, lookback)
    if source_vals is None or len(source_vals) == 0:
        raise ValueError(
            f"causal: no data for job {source_job.id} field '{source_field}'"
        )

    rng = np.random.default_rng()
    if len(source_vals) >= n_rows:
        # Take the most recent n_rows
        return source_vals[-n_rows:]
    # Not enough source rows — sample with replacement
    return rng.choice(source_vals, size=n_rows, replace=True)


# ---------------------------------------------------------------------------
# Sink read-back helpers
# ---------------------------------------------------------------------------


def _read_field_values(
    source_job: "GenerationJob",
    field: str,
    n: int,
    as_numeric: bool = False,
) -> Optional[np.ndarray]:
    """Dispatch to the correct sink reader based on source job's sink type."""
    sink_type = source_job.sink.type
    if sink_type == "delta":
        return _read_delta(source_job.sink.table, field, n, as_numeric)
    if sink_type == "file":
        return _read_file(
            source_job.sink.volume_path,
            source_job.sink.file_format,
            source_job.generator_name,
            field, n, as_numeric,
        )
    if sink_type == "zeromq":
        raise ValueError(
            "ZeroMQ sinks cannot be used as a correlation source (streaming-only, no read-back). "
            "Use a Delta or file sink on the source job instead."
        )
    raise ValueError(f"Unknown sink type: {sink_type!r}")


def _read_delta(
    table: str, field: str, n: int, as_numeric: bool
) -> Optional[np.ndarray]:
    """Query recent values of a field from a Delta table."""
    quoted = ".".join(f"`{p}`" for p in table.split("."))
    sql = f"SELECT `{field}` FROM {quoted} LIMIT {n}"

    # Path 1: DatabricksSession (serverless)
    try:
        from databricks.connect import DatabricksSession

        builder = DatabricksSession.builder.serverless(True)
        host = os.environ.get("DATABRICKS_HOST", "")
        token = os.environ.get("DATABRICKS_TOKEN", "")
        if host:
            builder = builder.host(host)
        if token:
            builder = builder.token(token)
        spark = builder.getOrCreate()
        pdf = spark.sql(sql).toPandas()
        return _to_array(pdf[field].values, as_numeric)
    except Exception as e1:
        logger.debug("Delta read (spark) failed: %s", e1)

    # Path 2: SDK Statement Execution via warehouse
    try:
        from databricks.sdk import WorkspaceClient
        from databricks.sdk.service.sql import EndpointInfoState, StatementState

        wc = WorkspaceClient()
        warehouses = list(wc.warehouses.list())
        running = [w for w in warehouses if w.state == EndpointInfoState.RUNNING]
        wh = running[0] if running else (warehouses[0] if warehouses else None)
        if wh is None:
            raise RuntimeError("No SQL warehouses found in workspace")

        resp = wc.statement_execution.execute_statement(
            warehouse_id=wh.id,
            statement=sql,
            wait_timeout="30s",
        )
        if resp.status.state not in (StatementState.SUCCEEDED,):
            err = resp.status.error
            raise RuntimeError(
                f"Query failed [{resp.status.state}]: "
                f"{err.error_code if err else '?'} — {err.message if err else ''}"
            )

        schema_cols = resp.manifest.schema.columns if resp.manifest else []
        col_idx = next(
            (i for i, c in enumerate(schema_cols) if c.name == field), 0
        )
        values = [row[col_idx] for row in (resp.result.data_array or [])]
        return _to_array(np.array(values, dtype=object), as_numeric)
    except Exception as e2:
        logger.warning("Delta read (warehouse) failed: %s", e2)
        return None


def _read_file(
    volume_path: str,
    file_format: str,
    generator_name: str,
    field: str,
    n: int,
    as_numeric: bool,
) -> Optional[np.ndarray]:
    """Read field values from the most recent files written by a FileSink."""
    import glob as _glob
    import json as _json

    ext = {"json": "jsonl", "csv": "csv", "txt": "txt"}.get(file_format, file_format)
    pattern = os.path.join(volume_path, f"{generator_name}_*.{ext}")
    files = sorted(_glob.glob(pattern))[-5:]  # use up to 5 most recent files

    if not files:
        logger.warning("No files found in %s matching pattern %s", volume_path, pattern)
        return None

    rows: list = []
    for fpath in reversed(files):  # newest first
        try:
            if file_format == "json":
                with open(fpath) as fh:
                    for line in fh:
                        line = line.strip()
                        if line:
                            val = _json.loads(line).get(field)
                            rows.append(val)
                            if len(rows) >= n:
                                break
            elif file_format in ("csv", "txt"):
                sep = "\t" if file_format == "txt" else ","
                chunk = pd.read_csv(fpath, sep=sep, usecols=[field], nrows=n - len(rows))
                rows.extend(chunk[field].tolist())
        except Exception as exc:
            logger.debug("Could not read file %s for correlation: %s", fpath, exc)
        if len(rows) >= n:
            break

    if not rows:
        return None
    return _to_array(np.array(rows[:n], dtype=object), as_numeric)


def _to_array(vals: np.ndarray, as_numeric: bool) -> np.ndarray:
    """Optionally coerce to float and strip NaNs."""
    if as_numeric:
        try:
            arr = vals.astype(float)
            return arr[~np.isnan(arr)]
        except (ValueError, TypeError):
            pass
    return vals
