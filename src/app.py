"""
FastAPI application — serves the React SPA and exposes the data-generator API.
"""
from __future__ import annotations

import logging
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from src import db
from src.mcp import router as mcp_router
from src.generators import get_generator, get_registry, invalidate_registry
from src.generators.distributions import DISTRIBUTION_REGISTRY
from src.generators.patterns import PATTERN_REGISTRY_META
from src.models import FieldBinding, FieldDistribution, JobCreate, PreviewRequest, SinkConfig
from src.sinks import SINK_SCHEMA
from src.scheduler import (
    create_job,
    delete_job,
    get_job,
    get_scheduler,
    list_jobs,
    restore_jobs_from_db,
    start_job,
    stop_job,
    update_job_bindings,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

UI_DIR = Path(__file__).resolve().parent.parent / "ui" / "dist"
CONFIGS_DIR = Path(__file__).resolve().parent / "generators" / "configs"


# ---------------------------------------------------------------------------
# Startup / shutdown
# ---------------------------------------------------------------------------


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 1. Connect to Lakebase, create schema, seed built-in configs from disk
    db.init_db(CONFIGS_DIR)

    # 2. Restore persisted jobs into the in-memory scheduler dict
    restore_jobs_from_db()

    # 3. Populate generator registry (from Lakebase or disk fallback)
    get_registry()
    get_scheduler()

    mode = "Lakebase" if db.is_available() else "in-memory (no Lakebase)"
    logger.info("App started — persistence mode: %s", mode)
    logger.info("Generators loaded: %s", sorted(get_registry().keys()))

    yield

    # Shutdown
    try:
        get_scheduler().shutdown(wait=False)
    except Exception:
        pass


app = FastAPI(title="Data Generator", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# MCP server (tools, transports, discovery) — entirely separate from the UI/API
app.include_router(mcp_router)


# ---------------------------------------------------------------------------
# Status / health
# ---------------------------------------------------------------------------


@app.get("/api/status")
def api_status() -> dict[str, Any]:
    return {
        "db_available": db.is_available(),
        "persistence_mode": "lakebase" if db.is_available() else "in_memory",
        "generator_count": len(get_registry()),
        "job_count": len(list_jobs()),
    }


# ---------------------------------------------------------------------------
# Generators
# ---------------------------------------------------------------------------


@app.get("/api/generators")
def api_list_generators() -> list[dict[str, Any]]:
    result = []
    for name, cls in get_registry().items():
        gen = cls()
        result.append({"name": gen.name, "description": gen.description, "field_count": len(gen.schema())})
    return result


@app.get("/api/generators/{name}/schema")
def api_generator_schema(name: str) -> dict[str, Any]:
    try:
        gen = get_generator(name)
    except KeyError:
        raise HTTPException(404, f"Generator '{name}' not found")
    return {
        "name": gen.name,
        "description": gen.description,
        "fields": [f.model_dump() for f in gen.schema()],
        "distributions": {k: v.model_dump() for k, v in gen.default_distributions().items()},
    }


# ---------------------------------------------------------------------------
# Table profiler
# ---------------------------------------------------------------------------


class ProfileRequest(BaseModel):
    table: str
    sample_size: int = 50_000


@app.post("/api/profile")
def api_profile_table(req: ProfileRequest) -> dict[str, Any]:
    """
    Profile an existing Unity Catalog table and return a generator config
    tuned to match its schema and column distributions.
    """
    from src.profiler import profile_table

    if not req.table.strip():
        raise HTTPException(400, "table name is required")
    try:
        result = profile_table(req.table.strip(), req.sample_size)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except RuntimeError as exc:
        raise HTTPException(503, str(exc))
    return result


# ---------------------------------------------------------------------------
# Preview
# ---------------------------------------------------------------------------


@app.post("/api/preview")
def api_preview(req: PreviewRequest) -> dict[str, Any]:
    try:
        gen = get_generator(req.generator)
    except KeyError:
        raise HTTPException(404, f"Generator '{req.generator}' not found")
    df = gen.generate(req.n_rows, req.distributions)
    for col in df.select_dtypes(include=["datetime64", "datetimetz"]).columns:
        df[col] = df[col].astype(str)
    for col in df.columns:
        if df[col].dtype == object:
            df[col] = df[col].astype(str)
    return {"columns": list(df.columns), "rows": df.values.tolist(), "row_count": len(df)}


# ---------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------


@app.post("/api/jobs")
def api_create_job(cfg: JobCreate) -> dict[str, Any]:
    try:
        get_generator(cfg.generator)
    except KeyError:
        raise HTTPException(404, f"Generator '{cfg.generator}' not found")
    job = create_job(cfg)
    return job.to_status().model_dump()


@app.get("/api/jobs")
def api_list_jobs() -> list[dict[str, Any]]:
    return [j.to_status().model_dump() for j in list_jobs()]


@app.get("/api/jobs/{job_id}")
def api_get_job(job_id: str) -> dict[str, Any]:
    job = get_job(job_id)
    if job is None:
        raise HTTPException(404, "Job not found")
    return job.to_status().model_dump()


@app.post("/api/jobs/{job_id}/start")
def api_start_job(job_id: str) -> dict[str, Any]:
    if not start_job(job_id):
        raise HTTPException(404, "Job not found")
    return get_job(job_id).to_status().model_dump()  # type: ignore[union-attr]


@app.post("/api/jobs/{job_id}/stop")
def api_stop_job(job_id: str) -> dict[str, Any]:
    if not stop_job(job_id):
        raise HTTPException(404, "Job not found")
    return get_job(job_id).to_status().model_dump()  # type: ignore[union-attr]


@app.delete("/api/jobs/{job_id}")
def api_delete_job(job_id: str) -> dict[str, str]:
    if not delete_job(job_id):
        raise HTTPException(404, "Job not found")
    return {"status": "deleted"}


class BindingsUpdateRequest(BaseModel):
    bindings: dict[str, Any]


@app.patch("/api/jobs/{job_id}/bindings")
def api_update_bindings(job_id: str, req: BindingsUpdateRequest) -> dict[str, Any]:
    """
    Replace all correlation bindings on a job.
    Safe to call on running jobs — takes effect on the next batch.
    """
    if not update_job_bindings(job_id, req.bindings):
        raise HTTPException(404, "Job not found")
    job = get_job(job_id)
    return job.to_status().model_dump()  # type: ignore[union-attr]


@app.get("/api/jobs/{job_id}/logs")
def api_job_logs(job_id: str) -> dict[str, Any]:
    job = get_job(job_id)
    if job is None:
        raise HTTPException(404, "Job not found")
    # Prefer DB logs (survives restarts); fall back to in-memory buffer
    logs = db.get_logs(job_id) if db.is_available() else job.logs
    return {"job_id": job_id, "logs": logs}


# ---------------------------------------------------------------------------
# Config CRUD — backed by Lakebase (disk fallback when DB unavailable)
# ---------------------------------------------------------------------------


class ConfigUpsertRequest(BaseModel):
    config: dict[str, Any]


def _safe_name(name: str) -> str:
    if not re.match(r"^[a-zA-Z0-9_-]+$", name):
        raise HTTPException(400, "Name must contain only letters, digits, underscores, or hyphens.")
    return name


@app.get("/api/configs")
def api_list_configs() -> list[dict[str, Any]]:
    """List all generator configs with summaries."""
    if db.is_available():
        return db.list_config_summaries()
    # Disk fallback
    configs = []
    for path in sorted(CONFIGS_DIR.glob("*.json")):
        try:
            import json
            cfg = json.loads(path.read_text())
            fields = [f for f in cfg.get("fields", []) if not f.get("internal", False)]
            configs.append({
                "file": path.name,
                "name": cfg.get("name", path.stem),
                "description": cfg.get("description", ""),
                "field_count": len(fields),
                "transform_count": len(cfg.get("transforms", [])),
                "is_builtin": True,
                "config": cfg,
            })
        except Exception as e:
            configs.append({"file": path.name, "name": path.stem, "error": str(e)})
    return configs


# Export must be registered BEFORE the {name} route or FastAPI will route
# /api/configs/export to api_get_config with name="export" (returning 404).
@app.get("/api/configs/export")
def api_export_configs(names: str | None = None) -> Any:
    """
    Export one or more generator configs as a portable JSON bundle.

    ?names=cfg1,cfg2   — export specific configs (comma-separated)
    (no param)         — export ALL configs (builtin + custom)

    Returns a JSON file attachment ready to import into any other instance.
    """
    import json as _json
    from datetime import datetime, timezone
    from fastapi.responses import Response

    # Collect configs
    if names:
        name_list = [n.strip() for n in names.split(",") if n.strip()]
        raw_configs: list[dict] = []
        for n in name_list:
            try:
                _safe_name(n)
            except HTTPException:
                continue
            if db.is_available():
                cfg = db.get_config(n)
            else:
                path = CONFIGS_DIR / f"{n}.json"
                cfg = _json.loads(path.read_text()) if path.exists() else None
            if cfg:
                raw_configs.append({
                    k: v for k, v in cfg.items()
                    if not k.startswith("_")
                })
    else:
        if db.is_available():
            summaries = db.list_config_summaries()
            raw_configs = [
                {k: v for k, v in s["config"].items() if not k.startswith("_")}
                for s in summaries
            ]
        else:
            raw_configs = []
            for path in sorted(CONFIGS_DIR.glob("*.json")):
                try:
                    raw_configs.append(_json.loads(path.read_text()))
                except Exception:
                    pass

    bundle = {
        "format":      EXPORT_FORMAT,
        "version":     EXPORT_VERSION,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "count":       len(raw_configs),
        "configs":     raw_configs,
    }

    filename = (
        f"datagen-export-{name_list[0]}.json"
        if names and len(name_list) == 1
        else "datagen-export.json"
    )

    return Response(
        content=_json.dumps(bundle, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/configs/{name}")
def api_get_config(name: str) -> dict[str, Any]:
    _safe_name(name)
    if db.is_available():
        cfg = db.get_config(name)
        if cfg is None:
            raise HTTPException(404, f"Config '{name}' not found")
        return cfg
    # Disk fallback
    import json
    path = CONFIGS_DIR / f"{name}.json"
    if not path.exists():
        raise HTTPException(404, f"Config '{name}' not found")
    return json.loads(path.read_text())


@app.post("/api/configs")
def api_create_config(req: ConfigUpsertRequest) -> dict[str, Any]:
    """Create a new generator config."""
    cfg = req.config
    name = cfg.get("name", "")
    if not name:
        raise HTTPException(400, "Config must include a 'name' field.")
    _safe_name(name)

    if db.is_available():
        existing = db.get_config(name)
        if existing is not None:
            raise HTTPException(409, f"Config '{name}' already exists. Use PUT to update.")
        db.upsert_config(cfg, is_builtin=False)
    else:
        import json
        path = CONFIGS_DIR / f"{name}.json"
        if path.exists():
            raise HTTPException(409, f"Config '{name}' already exists. Use PUT to update.")
        path.write_text(json.dumps(cfg, indent=2))

    invalidate_registry()
    return {"name": name, "created": True}


@app.put("/api/configs/{name}")
def api_update_config(name: str, req: ConfigUpsertRequest) -> dict[str, Any]:
    """Overwrite an existing generator config."""
    _safe_name(name)
    cfg = req.config
    cfg["name"] = name  # keep name consistent with the URL param

    if db.is_available():
        if db.get_config(name) is None:
            raise HTTPException(404, f"Config '{name}' not found. Use POST to create.")
        db.upsert_config(cfg, is_builtin=False)
    else:
        import json
        path = CONFIGS_DIR / f"{name}.json"
        if not path.exists():
            raise HTTPException(404, f"Config '{name}' not found. Use POST to create.")
        path.write_text(json.dumps(cfg, indent=2))

    invalidate_registry()
    return {"name": name, "updated": True}


@app.delete("/api/configs/{name}")
def api_delete_config(name: str) -> dict[str, Any]:
    _safe_name(name)
    if db.is_available():
        if not db.delete_config(name):
            raise HTTPException(404, f"Config '{name}' not found")
    else:
        path = CONFIGS_DIR / f"{name}.json"
        if not path.exists():
            raise HTTPException(404, f"Config '{name}' not found")
        path.unlink()

    invalidate_registry()
    return {"name": name, "deleted": True}


# ---------------------------------------------------------------------------
# Config export / import
# ---------------------------------------------------------------------------

EXPORT_FORMAT  = "data-generator-config-bundle"
EXPORT_VERSION = "1.0"


class ImportRequest(BaseModel):
    bundle: dict[str, Any]
    conflict_resolution: str = "skip"   # skip | overwrite | rename


class ImportResult(BaseModel):
    imported:    list[str]
    skipped:     list[str]
    overwritten: list[str]
    renamed:     dict[str, str]         # original_name → new_name
    errors:      list[dict[str, str]]   # [{name, reason}]


@app.post("/api/configs/import")
def api_import_configs(req: ImportRequest) -> ImportResult:
    """
    Import configs from a previously exported bundle.

    conflict_resolution:
      skip      — leave the existing config untouched (default)
      overwrite — replace the existing config with the imported one
      rename    — import under a new name with a numeric suffix (_2, _3, …)
    """
    import json as _json

    bundle = req.bundle

    # Basic validation
    if bundle.get("format") != EXPORT_FORMAT:
        raise HTTPException(
            400,
            f"Unrecognised bundle format '{bundle.get('format')}'. "
            f"Expected '{EXPORT_FORMAT}'.",
        )
    if bundle.get("version") != EXPORT_VERSION:
        raise HTTPException(
            400,
            f"Unsupported bundle version '{bundle.get('version')}'. "
            f"Expected '{EXPORT_VERSION}'.",
        )

    configs_to_import: list[dict] = bundle.get("configs", [])
    if not configs_to_import:
        raise HTTPException(400, "Bundle contains no configs.")

    resolution  = req.conflict_resolution
    imported:    list[str]        = []
    skipped:     list[str]        = []
    overwritten: list[str]        = []
    renamed:     dict[str, str]   = {}
    errors:      list[dict]       = []

    def _exists(name: str) -> bool:
        if db.is_available():
            return db.get_config(name) is not None
        return (CONFIGS_DIR / f"{name}.json").exists()

    def _write(cfg: dict, name: str) -> None:
        cfg = {**cfg, "name": name}
        if db.is_available():
            db.upsert_config(cfg, is_builtin=False)
        else:
            (CONFIGS_DIR / f"{name}.json").write_text(_json.dumps(cfg, indent=2))

    def _unique_name(base: str) -> str:
        n, i = base, 2
        while _exists(n):
            n = f"{base}_{i}"
            i += 1
        return n

    for cfg in configs_to_import:
        original_name = cfg.get("name", "").strip()
        if not original_name:
            errors.append({"name": "(unnamed)", "reason": "Config is missing a 'name' field."})
            continue

        try:
            _safe_name(original_name)
        except HTTPException as exc:
            errors.append({"name": original_name, "reason": str(exc.detail)})
            continue

        # Strip internal metadata
        clean_cfg = {k: v for k, v in cfg.items() if not k.startswith("_")}

        if not _exists(original_name):
            try:
                _write(clean_cfg, original_name)
                imported.append(original_name)
            except Exception as exc:
                errors.append({"name": original_name, "reason": str(exc)})
            continue

        # Conflict — apply chosen resolution
        if resolution == "skip":
            skipped.append(original_name)

        elif resolution == "overwrite":
            try:
                _write(clean_cfg, original_name)
                overwritten.append(original_name)
            except Exception as exc:
                errors.append({"name": original_name, "reason": str(exc)})

        elif resolution == "rename":
            new_name = _unique_name(original_name)
            try:
                _write(clean_cfg, new_name)
                renamed[original_name] = new_name
            except Exception as exc:
                errors.append({"name": original_name, "reason": str(exc)})

        else:
            errors.append({
                "name": original_name,
                "reason": f"Unknown conflict_resolution '{resolution}'.",
            })

    invalidate_registry()
    return ImportResult(
        imported=imported,
        skipped=skipped,
        overwritten=overwritten,
        renamed=renamed,
        errors=errors,
    )


# ---------------------------------------------------------------------------
# Schema introspection
# ---------------------------------------------------------------------------


@app.get("/api/schema/distributions")
def api_distribution_schema() -> dict[str, Any]:
    return {
        name: {
            "description": meta["description"],
            "params": {k: dict(v) for k, v in meta.get("params", {}).items()},
        }
        for name, meta in DISTRIBUTION_REGISTRY.items()
    }


@app.get("/api/schema/patterns")
def api_pattern_schema() -> dict[str, Any]:
    return {
        name: {
            "description": meta["description"],
            "params": {k: dict(v) for k, v in meta.get("params", {}).items()},
        }
        for name, meta in PATTERN_REGISTRY_META.items()
    }


@app.get("/api/schema/sinks")
def api_sink_schema() -> dict[str, Any]:
    """Return metadata for all available sink types."""
    return {
        name: {k: v for k, v in meta.items() if k != "fn"}
        for name, meta in SINK_SCHEMA.items()
    }


# ---------------------------------------------------------------------------
# Static / SPA fallback
# ---------------------------------------------------------------------------

if UI_DIR.is_dir():
    app.mount("/assets", StaticFiles(directory=UI_DIR / "assets"), name="assets")

    @app.get("/{full_path:path}")
    async def serve_spa(full_path: str):
        file_path = UI_DIR / full_path
        if file_path.is_file():
            return FileResponse(file_path)
        return FileResponse(UI_DIR / "index.html")
