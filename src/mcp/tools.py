"""
MCP tool implementations for the Data Generator app.

Each function here is called by the MCP protocol handler when a client
invokes the corresponding tool.  They delegate to the existing app logic
(generators, scheduler, profiler, db) and return plain dicts that the
protocol layer serialises into MCP tool-result content.

All public functions accept **kwargs matching their JSON Schema inputSchema
and return either a dict (success) or raise a ValueError (tool-level error
that becomes a tool-result with isError=True).
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime
from typing import Any

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Generator / schema tools
# ---------------------------------------------------------------------------


def list_generators() -> dict:
    """Return all registered generators with name, description, field_count."""
    from src.generators import get_registry

    result = []
    for name, cls in get_registry().items():
        gen = cls()
        result.append({
            "name":        gen.name,
            "description": gen.description,
            "field_count": len(gen.schema()),
        })
    return {
        "generators": sorted(result, key=lambda g: g["name"]),
        "count":      len(result),
    }


def get_generator_schema(generator_name: str) -> dict:
    """Return the full schema for a generator including fields and default distributions."""
    from src.generators import get_generator

    try:
        gen = get_generator(generator_name)
    except KeyError:
        raise ValueError(
            f"Generator '{generator_name}' not found. "
            "Use list_generators to see available generators."
        )

    return {
        "name":          gen.name,
        "description":   gen.description,
        "fields":        [f.model_dump() for f in gen.schema()],
        "distributions": {k: v.model_dump() for k, v in gen.default_distributions().items()},
    }


def preview_generator(
    generator_name: str,
    n_rows: int = 10,
    distributions: dict | None = None,
) -> dict:
    """
    Generate a small data preview without creating a job.

    Useful for validating distribution settings before committing
    to a long-running job.
    """
    from src.generators import get_generator
    from src.models import FieldDistribution

    n_rows = max(1, min(n_rows, 50))   # cap at 50 rows for MCP responses

    try:
        gen = get_generator(generator_name)
    except KeyError:
        raise ValueError(f"Generator '{generator_name}' not found.")

    dist_overrides: dict[str, FieldDistribution] = {}
    if distributions:
        for field_name, dist_raw in distributions.items():
            if isinstance(dist_raw, dict):
                dist_overrides[field_name] = FieldDistribution(**dist_raw)

    df = gen.generate(n_rows, dist_overrides)

    # Coerce timestamps and objects to strings for JSON serialisation
    for col in df.select_dtypes(include=["datetime64", "datetimetz"]).columns:
        df[col] = df[col].astype(str)
    for col in df.columns:
        if df[col].dtype == object:
            df[col] = df[col].astype(str)

    return {
        "generator":  generator_name,
        "row_count":  len(df),
        "columns":    list(df.columns),
        "rows":       df.values.tolist(),
        "note":       "This is a preview only — no data has been written anywhere.",
    }


# ---------------------------------------------------------------------------
# Profiler tools
# ---------------------------------------------------------------------------


async def profile_table(
    table: str,
    sample_size: int = 50_000,
    save_as: str | None = None,
) -> dict:
    """
    Profile an existing Unity Catalog table and generate a matching config.

    Runs column-level statistics to infer the best distribution for each
    field.  Optionally saves the result as a new generator config.
    """
    from src.profiler import profile_table as _profile

    loop = asyncio.get_event_loop()
    try:
        result = await loop.run_in_executor(
            None, lambda: _profile(table.strip(), sample_size)
        )
    except (ValueError, RuntimeError) as exc:
        raise ValueError(str(exc))

    config = result["config"]

    if save_as:
        # Validate and sanitise the name
        import re
        safe = re.sub(r"[^a-zA-Z0-9_-]", "_", save_as.strip())
        if not safe:
            raise ValueError("save_as must not be empty after sanitisation.")
        config["name"] = safe

        from src import db
        from src.generators import invalidate_registry

        if db.is_available():
            db.upsert_config(config, is_builtin=False)
        else:
            from pathlib import Path
            import json as _json
            configs_dir = Path(__file__).resolve().parent.parent / "generators" / "configs"
            (configs_dir / f"{safe}.json").write_text(_json.dumps(config, indent=2))
        invalidate_registry()

    return {
        "table":          result["table"],
        "row_count":      result["row_count"],
        "sampled_rows":   result["sampled_rows"],
        "warnings":       result["warnings"],
        "config_name":    config.get("name"),
        "saved":          bool(save_as),
        "field_count":    len(config.get("fields", [])),
        "skipped_columns": [
            c["name"] for c in result["columns"] if c.get("skipped")
        ],
        "inferred_distributions": {
            c["name"]: c["distribution"]["type"]
            for c in result["columns"]
            if not c.get("skipped") and c.get("distribution")
        },
        "config":         config,
    }


# ---------------------------------------------------------------------------
# Config export / import tools
# ---------------------------------------------------------------------------


def export_configs(names: list[str] | None = None) -> dict:
    """
    Export generator configs as a portable JSON bundle.

    Returns the bundle as a dict (the MCP client / calling agent can save
    it to a file or pass it directly to import_configs).
    """
    import json as _json
    from src import db
    from pathlib import Path

    configs_dir = Path(__file__).resolve().parent.parent / "generators" / "configs"

    def _strip(cfg: dict) -> dict:
        return {k: v for k, v in cfg.items() if not k.startswith("_")}

    if names:
        raw_configs = []
        for name in names:
            if db.is_available():
                cfg = db.get_config(name)
            else:
                path = configs_dir / f"{name}.json"
                cfg = _json.loads(path.read_text()) if path.exists() else None
            if cfg:
                raw_configs.append(_strip(cfg))
            else:
                logger.warning("Config '%s' not found — skipped in export.", name)
    else:
        if db.is_available():
            raw_configs = [_strip(s["config"]) for s in db.list_config_summaries()]
        else:
            raw_configs = []
            for path in sorted(configs_dir.glob("*.json")):
                try:
                    raw_configs.append(_json.loads(path.read_text()))
                except Exception:
                    pass

    bundle = {
        "format":      "data-generator-config-bundle",
        "version":     "1.0",
        "exported_at": datetime.utcnow().isoformat() + "Z",
        "count":       len(raw_configs),
        "configs":     raw_configs,
    }
    return {
        "bundle":        bundle,
        "config_names":  [c.get("name") for c in raw_configs],
        "count":         len(raw_configs),
        "note":          "Pass the 'bundle' field to import_configs on another instance.",
    }


def import_configs(
    bundle: dict,
    conflict_resolution: str = "skip",
) -> dict:
    """
    Import configs from a previously exported bundle.

    conflict_resolution: skip | overwrite | rename
    """
    import json as _json
    from pathlib import Path
    from src import db
    from src.generators import invalidate_registry

    if bundle.get("format") != "data-generator-config-bundle":
        raise ValueError(
            "Invalid bundle format. Expected a bundle produced by export_configs."
        )

    configs_to_import: list[dict] = bundle.get("configs", [])
    if not configs_to_import:
        raise ValueError("Bundle contains no configs.")

    configs_dir = Path(__file__).resolve().parent.parent / "generators" / "configs"

    def _exists(name: str) -> bool:
        if db.is_available():
            return db.get_config(name) is not None
        return (configs_dir / f"{name}.json").exists()

    def _write(cfg: dict, name: str) -> None:
        cfg = {**cfg, "name": name}
        if db.is_available():
            db.upsert_config(cfg, is_builtin=False)
        else:
            (configs_dir / f"{name}.json").write_text(_json.dumps(cfg, indent=2))

    def _unique_name(base: str) -> str:
        n, i = base, 2
        while _exists(n):
            n = f"{base}_{i}"
            i += 1
        return n

    imported: list[str]      = []
    skipped: list[str]       = []
    overwritten: list[str]   = []
    renamed: dict[str, str]  = {}
    errors: list[dict]       = []

    for cfg in configs_to_import:
        name = cfg.get("name", "").strip()
        if not name:
            errors.append({"name": "(unnamed)", "reason": "Missing name field."})
            continue
        clean = {k: v for k, v in cfg.items() if not k.startswith("_")}
        try:
            if not _exists(name):
                _write(clean, name)
                imported.append(name)
            elif conflict_resolution == "skip":
                skipped.append(name)
            elif conflict_resolution == "overwrite":
                _write(clean, name)
                overwritten.append(name)
            elif conflict_resolution == "rename":
                new_name = _unique_name(name)
                _write(clean, new_name)
                renamed[name] = new_name
            else:
                errors.append({"name": name, "reason": f"Unknown conflict_resolution '{conflict_resolution}'."})
        except Exception as exc:
            errors.append({"name": name, "reason": str(exc)})

    invalidate_registry()
    return {
        "imported":    imported,
        "skipped":     skipped,
        "overwritten": overwritten,
        "renamed":     renamed,
        "errors":      errors,
        "summary":     (
            f"Imported {len(imported)}, overwritten {len(overwritten)}, "
            f"renamed {len(renamed)}, skipped {len(skipped)}, "
            f"errors {len(errors)}."
        ),
    }


# ---------------------------------------------------------------------------
# Job management tools
# ---------------------------------------------------------------------------


def list_jobs_tool() -> dict:
    """List all data generation jobs with their current status."""
    from src.scheduler import list_jobs

    jobs = list_jobs()
    return {
        "jobs": [
            {
                "id":                j.to_status().id,
                "name":              j.to_status().name,
                "generator_name":    j.to_status().generator_name,
                "status":            j.to_status().status,
                "mode":              j.to_status().mode,
                "rows_per_batch":    j.to_status().rows_per_batch,
                "interval_seconds":  j.to_status().interval_seconds,
                "total_rows_written": j.to_status().total_rows_written,
                "batches_completed": j.to_status().batches_completed,
                "sink_type":         j.to_status().sink.type,
                "sink_destination":  j.to_status().sink.destination_label,
                "last_run_at":       j.to_status().last_run_at.isoformat() if j.to_status().last_run_at else None,
                "error_message":     j.to_status().error_message,
            }
            for j in jobs
        ],
        "count":   len(jobs),
        "running": sum(1 for j in jobs if j.status == "running"),
    }


def get_job_status_tool(job_id: str) -> dict:
    """Get detailed status and recent logs for a specific job."""
    from src.scheduler import get_job
    from src import db

    job = get_job(job_id)
    if job is None:
        raise ValueError(f"Job '{job_id}' not found.")

    status = job.to_status()
    logs   = db.get_logs(job_id, limit=20) if db.is_available() else job.logs[-20:]

    return {
        "id":                status.id,
        "name":              status.name,
        "generator_name":    status.generator_name,
        "status":            status.status,
        "mode":              status.mode,
        "rows_per_batch":    status.rows_per_batch,
        "interval_seconds":  status.interval_seconds,
        "total_rows_written": status.total_rows_written,
        "batches_completed": status.batches_completed,
        "sink_type":         status.sink.type,
        "sink_destination":  status.sink.destination_label,
        "created_at":        status.created_at.isoformat(),
        "last_run_at":       status.last_run_at.isoformat() if status.last_run_at else None,
        "error_message":     status.error_message,
        "recent_logs":       logs,
    }


def create_job_tool(
    name: str,
    generator: str,
    sink_type: str = "delta",
    delta_table: str = "",
    volume_path: str = "",
    file_format: str = "json",
    zmq_endpoint: str = "",
    mode: str = "batch",
    rows_per_batch: int = 1000,
    interval_seconds: int = 60,
    distributions: dict | None = None,
    auto_start: bool = True,
) -> dict:
    """Create (and optionally start) a data generation job."""
    from src.generators import get_generator as _get_gen
    from src.models import FieldDistribution, JobCreate, SinkConfig
    from src.scheduler import create_job, start_job

    # Validate generator exists
    try:
        _get_gen(generator)
    except KeyError:
        raise ValueError(
            f"Generator '{generator}' not found. "
            "Use list_generators to see available generators."
        )

    # Build sink config
    sink = SinkConfig(type=sink_type)
    if sink_type == "delta":
        if not delta_table:
            raise ValueError("delta_table is required when sink_type is 'delta'.")
        sink.table = delta_table
    elif sink_type == "file":
        if not volume_path:
            raise ValueError("volume_path is required when sink_type is 'file'.")
        sink.volume_path = volume_path
        sink.file_format  = file_format
    elif sink_type == "zeromq":
        if not zmq_endpoint:
            raise ValueError("zmq_endpoint is required when sink_type is 'zeromq'.")
        sink.endpoint = zmq_endpoint

    # Build distribution overrides
    dist_overrides: dict[str, FieldDistribution] = {}
    if distributions:
        for field_name, dist_raw in distributions.items():
            if isinstance(dist_raw, dict):
                dist_overrides[field_name] = FieldDistribution(**dist_raw)

    cfg = JobCreate(
        name=name,
        generator=generator,
        distributions=dist_overrides,
        sink=sink,
        mode=mode,
        rows_per_batch=max(1, rows_per_batch),
        interval_seconds=max(1, interval_seconds),
    )

    job = create_job(cfg)

    started = False
    if auto_start:
        started = start_job(job.id)

    return {
        "job_id":   job.id,
        "name":     job.name,
        "status":   job.status,
        "started":  started,
        "generator": generator,
        "sink_type": sink_type,
        "sink_destination": job.sink.destination_label,
        "mode":      mode,
        "rows_per_batch": rows_per_batch,
        "interval_seconds": interval_seconds,
        "message":  (
            f"Job '{name}' created and started."
            if started else
            f"Job '{name}' created but not yet started — call start_job to start it."
        ),
    }


def stop_job_tool(job_id: str) -> dict:
    """Stop a running job."""
    from src.scheduler import stop_job, get_job

    if not stop_job(job_id):
        raise ValueError(f"Job '{job_id}' not found.")
    job = get_job(job_id)
    return {
        "job_id":  job_id,
        "name":    job.name if job else "",
        "status":  job.status if job else "stopped",
        "message": f"Job '{job_id}' stopped.",
    }


def delete_job_tool(job_id: str) -> dict:
    """Permanently delete a job."""
    from src.scheduler import delete_job, get_job

    job = get_job(job_id)
    name = job.name if job else job_id
    if not delete_job(job_id):
        raise ValueError(f"Job '{job_id}' not found.")
    return {
        "job_id":  job_id,
        "name":    name,
        "message": f"Job '{name}' deleted.",
    }
