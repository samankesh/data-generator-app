"""
Lakebase (PostgreSQL) persistence layer.

Tables
------
  generator_configs  — JSON generator definitions (seeded from disk, user-editable via UI)
  generation_jobs    — Job state: tuned distributions, counters, status
  job_logs           — Rolling log entries per job (capped at LOG_RETENTION rows)

Graceful fallback
-----------------
When LAKEBASE_HOST is not set (local dev without a Lakebase instance), every
function logs a warning and returns a safe empty value so the app continues
running in memory-only mode.
"""
from __future__ import annotations

import json
import logging
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Generator, Optional

logger = logging.getLogger(__name__)

# Max log rows retained per job in the DB (oldest are pruned on insert)
LOG_RETENTION = 200

# ---------------------------------------------------------------------------
# Connection pool (module-level singleton)
# ---------------------------------------------------------------------------

_pool: Any = None           # psycopg2.pool.ThreadedConnectionPool | None
_db_available: bool = False


def is_available() -> bool:
    return _db_available


def _fetch_lakebase_credential(access_token: str, endpoint_path: str, workspace_host: str) -> tuple[str, str]:
    """
    Exchange an access token for a Lakebase-specific database credential.

    Returns (username, lakebase_password) where username is decoded from
    the credential JWT's sub claim and lakebase_password is the token to
    use as the PostgreSQL password.

    This allows a PAT or M2M token to be used as the API-level access token
    while the actual Lakebase connection uses the proper credential format.
    """
    import urllib.request as _ur, base64 as _b64

    host = workspace_host.strip().rstrip("/")
    if host and not host.startswith("http"):
        host = f"https://{host}"

    url = f"{host}/api/2.0/postgres/credentials"
    body = json.dumps({"endpoint": endpoint_path}).encode()
    req = _ur.Request(
        url,
        data=body,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    resp = _ur.urlopen(req, timeout=15)
    lakebase_token = json.loads(resp.read()).get("token", "")

    # Decode sub from JWT (no signature verification needed — Lakebase validates it)
    if lakebase_token:
        try:
            parts = lakebase_token.split(".")
            pad = parts[1] + "=" * (-len(parts[1]) % 4)
            sub = json.loads(_b64.b64decode(pad)).get("sub", "")
        except Exception:
            sub = ""
        return sub, lakebase_token
    return "", ""


def _build_dsn() -> str:
    """Assemble the PostgreSQL DSN from environment variables.

    Credential resolution order:
      1. LAKEBASE_PASSWORD — explicit static credential (use as-is)
      2. DATABRICKS_TOKEN  — used as API access token to call the Lakebase
                             credentials endpoint, which returns a short-lived
                             Lakebase-specific token. The token's JWT sub is
                             used as the username. This approach works with
                             both PATs and M2M tokens from the token owner.
      3. No password       — connection will fail gracefully (in-memory mode)
    """
    host     = (os.getenv("LAKEBASE_HOST")     or os.getenv("DATABASE_HOST", "")).strip()
    port     = (os.getenv("LAKEBASE_PORT")     or os.getenv("DATABASE_PORT", "5432")).strip()
    database = (os.getenv("LAKEBASE_DATABASE") or os.getenv("DATABASE_NAME", "datagen_app")).strip()

    if not host:
        raise EnvironmentError("LAKEBASE_HOST is not set — cannot connect to Lakebase.")

    # --- Password resolution ---
    explicit_password = (os.getenv("LAKEBASE_PASSWORD") or os.getenv("DATABASE_PASSWORD", "")).strip()

    if explicit_password:
        # Explicit password set — use it directly with explicit user
        user = (os.getenv("LAKEBASE_USER") or os.getenv("DATABASE_USER") or "token").strip()
        password = explicit_password

    else:
        # Attempt to exchange DATABRICKS_TOKEN for a Lakebase-specific credential
        api_token       = os.getenv("DATABRICKS_TOKEN", "").strip()
        endpoint_path   = os.getenv("LAKEBASE_ENDPOINT_PATH", "").strip()
        workspace_host  = os.getenv("DATABRICKS_HOST", "").strip()

        if api_token and endpoint_path and workspace_host:
            try:
                sub, lakebase_token = _fetch_lakebase_credential(api_token, endpoint_path, workspace_host)
                if lakebase_token and sub:
                    logger.info("Lakebase credential obtained via DATABRICKS_TOKEN (sub=%s)", sub)
                    user     = os.getenv("LAKEBASE_USER", sub).strip() or sub
                    password = lakebase_token
                else:
                    raise ValueError("Empty credential returned")
            except Exception as exc:
                logger.warning("Lakebase credential fetch failed: %s — no DB connection.", exc)
                user = password = ""
        else:
            logger.warning(
                "No Lakebase credentials available. "
                "Set DATABRICKS_TOKEN + LAKEBASE_ENDPOINT_PATH, or LAKEBASE_PASSWORD."
            )
            user = password = ""

    if not password:
        raise EnvironmentError("Lakebase password unavailable — cannot connect.")

    return f"host={host} port={port} dbname={database} user={user} password={password} sslmode=require"


@contextmanager
def _conn() -> Generator:
    """Yield a connection from the pool; commit on success, rollback on error."""
    global _db_available
    if _pool is None:
        yield None
        return
    try:
        import psycopg2.pool as _pool_mod  # noqa: F401 — already imported at init
        c = _pool.getconn()
    except Exception as exc:
        logger.error("Failed to acquire DB connection: %s", exc)
        yield None
        return
    try:
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        _pool.putconn(c)


# ---------------------------------------------------------------------------
# Initialisation
# ---------------------------------------------------------------------------

def init_db(configs_dir: Path) -> None:
    """Connect to Lakebase, create the schema, seed built-in configs from disk.

    Safe to call multiple times — uses CREATE TABLE IF NOT EXISTS / ON CONFLICT DO NOTHING.
    If the host is not configured, logs a warning and skips.
    """
    global _pool, _db_available

    try:
        import psycopg2
        import psycopg2.pool
        dsn = _build_dsn()
        _pool = psycopg2.pool.ThreadedConnectionPool(minconn=1, maxconn=10, dsn=dsn)
        _db_available = True
        logger.info("Lakebase connection pool initialised.")
    except EnvironmentError as exc:
        logger.warning("%s — running in memory-only mode.", exc)
        return
    except Exception as exc:
        logger.error("Could not connect to Lakebase: %s — running in memory-only mode.", exc)
        return

    _create_schema()
    _seed_configs(configs_dir)


def _create_schema() -> None:
    import psycopg2.extras  # noqa: F401

    with _conn() as c:
        if c is None:
            return
        with c.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS generator_configs (
                    name        VARCHAR(255) PRIMARY KEY,
                    description TEXT DEFAULT '',
                    config      JSONB NOT NULL,
                    is_builtin  BOOLEAN NOT NULL DEFAULT FALSE,
                    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
                );
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS generation_jobs (
                    id                 VARCHAR(50) PRIMARY KEY,
                    name               VARCHAR(255) NOT NULL,
                    generator_name     VARCHAR(255) NOT NULL,
                    distributions      JSONB NOT NULL DEFAULT '{}',
                    output_table       VARCHAR(500) NOT NULL DEFAULT '',
                    sink_type          VARCHAR(50)  NOT NULL DEFAULT 'delta',
                    sink_config        JSONB        NOT NULL DEFAULT '{}',
                    bindings           JSONB        NOT NULL DEFAULT '{}',
                    mode               VARCHAR(50)  NOT NULL DEFAULT 'batch',
                    rows_per_batch     INTEGER      NOT NULL DEFAULT 1000,
                    interval_seconds   INTEGER      NOT NULL DEFAULT 60,
                    status             VARCHAR(50)  NOT NULL DEFAULT 'stopped',
                    total_rows_written BIGINT       NOT NULL DEFAULT 0,
                    batches_completed  INTEGER      NOT NULL DEFAULT 0,
                    created_at         TIMESTAMPTZ  NOT NULL,
                    last_run_at        TIMESTAMPTZ,
                    error_message      TEXT,
                    updated_at         TIMESTAMPTZ  NOT NULL DEFAULT NOW()
                );
            """)
            # Migrations: add columns to existing tables that pre-date this schema
            cur.execute("ALTER TABLE generation_jobs ADD COLUMN IF NOT EXISTS sink_type VARCHAR(50) NOT NULL DEFAULT 'delta'")
            cur.execute("ALTER TABLE generation_jobs ADD COLUMN IF NOT EXISTS sink_config JSONB NOT NULL DEFAULT '{}'")
            cur.execute("ALTER TABLE generation_jobs ADD COLUMN IF NOT EXISTS output_table VARCHAR(500) NOT NULL DEFAULT ''")
            cur.execute("ALTER TABLE generation_jobs ADD COLUMN IF NOT EXISTS bindings JSONB NOT NULL DEFAULT '{}'")

            cur.execute("""
                CREATE TABLE IF NOT EXISTS job_logs (
                    id        BIGSERIAL PRIMARY KEY,
                    job_id    VARCHAR(50)  NOT NULL,
                    message   TEXT         NOT NULL,
                    logged_at TIMESTAMPTZ  NOT NULL DEFAULT NOW()
                );
            """)
            cur.execute("""
                CREATE INDEX IF NOT EXISTS idx_job_logs_job_id_id
                    ON job_logs (job_id, id DESC);
            """)
    logger.info("Lakebase schema verified.")


def _seed_configs(configs_dir: Path) -> None:
    """Insert built-in JSON configs (disk → DB). Skips names already present."""
    if not configs_dir.exists():
        return

    seeded = 0
    with _conn() as c:
        if c is None:
            return
        with c.cursor() as cur:
            for path in sorted(configs_dir.glob("*.json")):
                try:
                    cfg = json.loads(path.read_text())
                    cur.execute(
                        """
                        INSERT INTO generator_configs (name, description, config, is_builtin)
                        VALUES (%s, %s, %s, TRUE)
                        ON CONFLICT (name) DO NOTHING
                        """,
                        (cfg.get("name", path.stem), cfg.get("description", ""), json.dumps(cfg)),
                    )
                    seeded += 1
                except Exception as exc:
                    logger.warning("Failed to seed config %s: %s", path.name, exc)
    logger.info("Seeded %d built-in configs to Lakebase.", seeded)


# ---------------------------------------------------------------------------
# Config CRUD
# ---------------------------------------------------------------------------

def load_all_configs() -> list[dict]:
    """Return all generator configs as dicts, ordered by name."""
    with _conn() as c:
        if c is None:
            return []
        import psycopg2.extras
        with c.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT name, description, config, is_builtin, created_at, updated_at FROM generator_configs ORDER BY name")
            return [
                {**row["config"], "_is_builtin": row["is_builtin"],
                 "_created_at": row["created_at"], "_updated_at": row["updated_at"]}
                for row in cur.fetchall()
            ]


def get_config(name: str) -> Optional[dict]:
    with _conn() as c:
        if c is None:
            return None
        import psycopg2.extras
        with c.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT config, is_builtin FROM generator_configs WHERE name = %s", (name,))
            row = cur.fetchone()
            if row is None:
                return None
            return {**row["config"], "_is_builtin": row["is_builtin"]}


def upsert_config(config: dict, is_builtin: bool = False) -> bool:
    """Insert or fully replace a config. Returns True on success."""
    name = config.get("name", "")
    if not name:
        return False
    with _conn() as c:
        if c is None:
            return False
        with c.cursor() as cur:
            cur.execute(
                """
                INSERT INTO generator_configs (name, description, config, is_builtin, updated_at)
                VALUES (%s, %s, %s, %s, NOW())
                ON CONFLICT (name) DO UPDATE SET
                    description = EXCLUDED.description,
                    config      = EXCLUDED.config,
                    is_builtin  = EXCLUDED.is_builtin,
                    updated_at  = NOW()
                """,
                (name, config.get("description", ""), json.dumps(config), is_builtin),
            )
        return True


def delete_config(name: str) -> bool:
    with _conn() as c:
        if c is None:
            return False
        with c.cursor() as cur:
            cur.execute("DELETE FROM generator_configs WHERE name = %s", (name,))
            return cur.rowcount > 0


def list_config_summaries() -> list[dict]:
    """Return lightweight summaries (no full config body) for the listing API."""
    with _conn() as c:
        if c is None:
            return []
        import psycopg2.extras
        with c.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("""
                SELECT
                    name,
                    description,
                    config,
                    is_builtin,
                    created_at,
                    updated_at
                FROM generator_configs
                ORDER BY name
            """)
            rows = cur.fetchall()
            result = []
            for row in rows:
                cfg = row["config"]
                fields = [f for f in cfg.get("fields", []) if not f.get("internal", False)]
                result.append({
                    "file":            f"{row['name']}.json",
                    "name":            row["name"],
                    "description":     row["description"] or "",
                    "field_count":     len(fields),
                    "transform_count": len(cfg.get("transforms", [])),
                    "is_builtin":      row["is_builtin"],
                    "created_at":      row["created_at"].isoformat() if row["created_at"] else None,
                    "updated_at":      row["updated_at"].isoformat() if row["updated_at"] else None,
                    "config":          cfg,
                })
            return result


# ---------------------------------------------------------------------------
# Job CRUD
# ---------------------------------------------------------------------------

def upsert_job(job: Any) -> None:
    """Persist (insert or update) a GenerationJob to the DB."""
    dists_json = json.dumps({k: v.model_dump() for k, v in job.distributions.items()})
    sink_json = json.dumps(job.sink.model_dump())
    bindings_json = json.dumps({k: v.model_dump() for k, v in job.bindings.items()})
    # output_table kept for backward-compat display; derive from sink for delta
    output_table = job.sink.table if job.sink.type == "delta" else ""

    with _conn() as c:
        if c is None:
            return
        with c.cursor() as cur:
            cur.execute(
                """
                INSERT INTO generation_jobs
                    (id, name, generator_name, distributions, output_table,
                     sink_type, sink_config, bindings,
                     mode, rows_per_batch, interval_seconds, status,
                     total_rows_written, batches_completed, created_at,
                     last_run_at, error_message, updated_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW())
                ON CONFLICT (id) DO UPDATE SET
                    name               = EXCLUDED.name,
                    distributions      = EXCLUDED.distributions,
                    output_table       = EXCLUDED.output_table,
                    sink_type          = EXCLUDED.sink_type,
                    sink_config        = EXCLUDED.sink_config,
                    bindings           = EXCLUDED.bindings,
                    mode               = EXCLUDED.mode,
                    rows_per_batch     = EXCLUDED.rows_per_batch,
                    interval_seconds   = EXCLUDED.interval_seconds,
                    status             = EXCLUDED.status,
                    total_rows_written = EXCLUDED.total_rows_written,
                    batches_completed  = EXCLUDED.batches_completed,
                    last_run_at        = EXCLUDED.last_run_at,
                    error_message      = EXCLUDED.error_message,
                    updated_at         = NOW()
                """,
                (
                    job.id, job.name, job.generator_name, dists_json,
                    output_table, job.sink.type, sink_json, bindings_json,
                    job.mode, job.rows_per_batch, job.interval_seconds,
                    job.status, job.total_rows_written, job.batches_completed,
                    job.created_at, job.last_run_at, job.error_message,
                ),
            )


def load_all_jobs() -> list[Any]:
    """Reconstruct GenerationJob objects from the DB. Called on startup."""
    from src.models import GenerationJob  # local import to avoid circularity

    with _conn() as c:
        if c is None:
            return []
        import psycopg2.extras
        with c.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("""
                SELECT id, name, generator_name, distributions, output_table,
                       sink_type, sink_config, bindings,
                       mode, rows_per_batch, interval_seconds, status,
                       total_rows_written, batches_completed, created_at,
                       last_run_at, error_message
                FROM generation_jobs
                ORDER BY created_at
            """)
            rows = cur.fetchall()

    jobs = []
    for row in rows:
        try:
            jobs.append(GenerationJob.from_row(dict(row)))
        except Exception as exc:
            logger.warning("Could not restore job %s: %s", row.get("id"), exc)
    return jobs


def delete_job(job_id: str) -> bool:
    with _conn() as c:
        if c is None:
            return False
        with c.cursor() as cur:
            cur.execute("DELETE FROM job_logs WHERE job_id = %s", (job_id,))
            cur.execute("DELETE FROM generation_jobs WHERE id = %s", (job_id,))
            return cur.rowcount > 0


# ---------------------------------------------------------------------------
# Log CRUD
# ---------------------------------------------------------------------------

def append_log(job_id: str, message: str) -> None:
    """Insert one log line and prune rows beyond LOG_RETENTION for this job."""
    with _conn() as c:
        if c is None:
            return
        with c.cursor() as cur:
            cur.execute(
                "INSERT INTO job_logs (job_id, message) VALUES (%s, %s)",
                (job_id, message),
            )
            # Prune oldest rows beyond the retention cap
            cur.execute(
                """
                DELETE FROM job_logs
                WHERE job_id = %s
                  AND id NOT IN (
                      SELECT id FROM job_logs
                      WHERE job_id = %s
                      ORDER BY id DESC
                      LIMIT %s
                  )
                """,
                (job_id, job_id, LOG_RETENTION),
            )


def get_logs(job_id: str, limit: int = 100) -> list[str]:
    """Return the most recent *limit* log lines for a job, oldest first."""
    with _conn() as c:
        if c is None:
            return []
        with c.cursor() as cur:
            cur.execute(
                """
                SELECT message FROM (
                    SELECT id, message FROM job_logs
                    WHERE job_id = %s
                    ORDER BY id DESC
                    LIMIT %s
                ) sub
                ORDER BY id ASC
                """,
                (job_id, limit),
            )
            return [row[0] for row in cur.fetchall()]
