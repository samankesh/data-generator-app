"""
APScheduler-based job manager with Lakebase persistence and pluggable sinks.

Each running job has:
  - A GenerationJob in _jobs       (in-memory state, synced to Lakebase)
  - A BaseSink instance in _sinks  (live connection/socket, not persisted)

Sinks are created on start_job() and closed on stop_job()/delete_job()/error.
"""
from __future__ import annotations

import logging
import traceback
from datetime import datetime
from threading import Lock
from typing import Optional

from apscheduler.schedulers.background import BackgroundScheduler

from src.generators import get_generator
from src.models import GenerationJob, JobCreate
from src.sinks.base import BaseSink

logger = logging.getLogger(__name__)

_scheduler: Optional[BackgroundScheduler] = None
_jobs: dict[str, GenerationJob] = {}
_sinks: dict[str, BaseSink] = {}          # job_id → live sink instance
_lock = Lock()


def get_scheduler() -> BackgroundScheduler:
    global _scheduler
    if _scheduler is None:
        _scheduler = BackgroundScheduler(daemon=True)
        _scheduler.start()
        logger.info("APScheduler started.")
    return _scheduler


# ---------------------------------------------------------------------------
# Startup recovery
# ---------------------------------------------------------------------------

def restore_jobs_from_db() -> None:
    """Load persisted jobs from Lakebase. Running jobs come back as stopped."""
    from src import db

    if not db.is_available():
        logger.info("DB not available — skipping job restore.")
        return

    jobs = db.load_all_jobs()
    with _lock:
        for job in jobs:
            _jobs[job.id] = job
            logger.info("Restored job %s (%s) status=%s", job.id, job.name, job.status)
    logger.info("Restored %d job(s) from Lakebase.", len(jobs))


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------

def create_job(cfg: JobCreate) -> GenerationJob:
    from src import db

    job = GenerationJob(cfg)
    with _lock:
        _jobs[job.id] = job

    msg = (
        f"Job created: generator={job.generator_name} "
        f"sink={job.sink.type}:{job.sink.destination_label}"
    )
    job.add_log(msg)
    db.upsert_job(job)
    db.append_log(job.id, msg)
    return job


def get_job(job_id: str) -> Optional[GenerationJob]:
    return _jobs.get(job_id)


def list_jobs() -> list[GenerationJob]:
    return list(_jobs.values())


def update_job_bindings(job_id: str, bindings: dict) -> bool:
    """
    Replace all correlation bindings on a job.
    Takes effect on the next batch — no stop/restart required.
    """
    from src import db
    from src.models import FieldBinding

    job = _jobs.get(job_id)
    if job is None:
        return False

    job.bindings = {k: FieldBinding(**v) if isinstance(v, dict) else v for k, v in bindings.items()}
    msg = f"Bindings updated: {list(job.bindings.keys()) or 'none'}"
    job.add_log(msg)
    db.upsert_job(job)
    db.append_log(job_id, msg)
    return True


def delete_job(job_id: str) -> bool:
    from src import db

    job = _jobs.get(job_id)
    if job is None:
        return False
    if job.status == "running":
        stop_job(job_id)
    _close_sink(job_id)
    with _lock:
        _jobs.pop(job_id, None)
    db.delete_job(job_id)
    return True


# ---------------------------------------------------------------------------
# Start / Stop
# ---------------------------------------------------------------------------

def start_job(job_id: str) -> bool:
    from src import db
    from src.sinks import create_sink

    job = _jobs.get(job_id)
    if job is None:
        return False
    if job.status == "running":
        return True

    # Instantiate the sink (may bind a socket, open a file handle, etc.)
    try:
        sink = create_sink(job.sink, generator_name=job.generator_name)
        with _lock:
            _sinks[job_id] = sink
        logger.info("Sink created for job %s: %s", job_id, sink.label)
    except Exception as exc:
        job.status = "error"
        job.error_message = str(exc)
        msg = f"ERROR creating sink: {exc}"
        job.add_log(msg)
        db.upsert_job(job)
        db.append_log(job.id, msg)
        return False

    interval = job.interval_seconds
    if job.mode == "continuous" and interval <= 0:
        interval = 5

    get_scheduler().add_job(
        _run_batch,
        "interval",
        seconds=interval,
        id=job_id,
        args=[job_id],
        replace_existing=True,
        max_instances=1,
        next_run_time=datetime.utcnow(),
    )

    job.status = "running"
    job.error_message = None
    msg = (
        f"Job started — sink={job.sink.type}:{sink.label} "
        f"mode={job.mode} interval={interval}s rows/batch={job.rows_per_batch}"
    )
    job.add_log(msg)
    db.upsert_job(job)
    db.append_log(job.id, msg)
    return True


def stop_job(job_id: str) -> bool:
    from src import db

    job = _jobs.get(job_id)
    if job is None:
        return False

    try:
        get_scheduler().remove_job(job_id)
    except Exception:
        pass

    _close_sink(job_id)

    job.status = "stopped"
    msg = "Job stopped."
    job.add_log(msg)
    db.upsert_job(job)
    db.append_log(job.id, msg)
    return True


def _close_sink(job_id: str) -> None:
    sink = _sinks.pop(job_id, None)
    if sink is not None:
        try:
            sink.close()
        except Exception as exc:
            logger.warning("Error closing sink for job %s: %s", job_id, exc)


# ---------------------------------------------------------------------------
# Batch execution
# ---------------------------------------------------------------------------

def _run_batch(job_id: str) -> None:
    from src import db

    job = _jobs.get(job_id)
    sink = _sinks.get(job_id)

    if job is None or job.status != "running" or sink is None:
        return

    try:
        gen = get_generator(job.generator_name)

        # Resolve correlation bindings (if any) before generating
        resolved_fields: dict = {}
        effective_n_rows = job.rows_per_batch
        if job.bindings:
            from src.correlation import resolve_bindings
            resolved_fields, effective_n_rows = resolve_bindings(job, job.rows_per_batch)

        df = gen.generate(effective_n_rows, job.distributions, resolved_fields=resolved_fields)
        rows_written = sink.write(df, job.batches_completed + 1)

        job.total_rows_written += rows_written
        job.batches_completed += 1
        job.last_run_at = datetime.utcnow()
        msg = (
            f"Batch #{job.batches_completed}: {rows_written} rows → "
            f"{sink.label} (total={job.total_rows_written})"
        )
        job.add_log(msg)
        db.upsert_job(job)
        db.append_log(job.id, msg)

    except Exception:
        tb = traceback.format_exc()
        logger.error("Job %s batch failed:\n%s", job_id, tb)
        job.status = "error"
        job.error_message = tb.splitlines()[-1]
        msg = f"ERROR: {job.error_message}"
        job.add_log(msg)
        db.upsert_job(job)
        db.append_log(job.id, msg)
        _close_sink(job_id)
        try:
            get_scheduler().remove_job(job_id)
        except Exception:
            pass
