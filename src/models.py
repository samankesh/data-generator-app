from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field


class FieldDistribution(BaseModel):
    type: str
    params: dict[str, Any] = Field(default_factory=dict)


class FieldBinding(BaseModel):
    """
    Links one field on this job to a field on an existing job for correlated generation.

    correlation_type options:
      shared_pool  — sample field values from the source job's recent sink output (FK integrity)
      statistical  — generate values with approximate Pearson correlation to source field
      time_signal  — scale this job's rows_per_batch by source throughput ratio
      causal       — row-aligned: use source field values directly (parent-child dependency)
    """
    source_job_id: str
    source_field: str
    correlation_type: str  # shared_pool | statistical | time_signal | causal
    params: dict[str, Any] = Field(default_factory=dict)


class FieldSchema(BaseModel):
    name: str
    type: str
    distribution: FieldDistribution


class GeneratorInfo(BaseModel):
    name: str
    description: str
    field_count: int


class PreviewRequest(BaseModel):
    generator: str
    distributions: dict[str, FieldDistribution] = Field(default_factory=dict)
    n_rows: int = 20


# ---------------------------------------------------------------------------
# Sink configuration
# ---------------------------------------------------------------------------

class SinkConfig(BaseModel):
    type: str = "delta"  # delta | file | zeromq

    # Delta
    table: str = ""  # catalog.schema.table

    # File (UC Volume)
    volume_path: str = ""   # /Volumes/catalog/schema/volume/subdir
    file_format: str = "json"  # json | csv | txt

    # ZeroMQ
    endpoint: str = ""          # tcp://*:5555 or tcp://host:5555
    zmq_pattern: str = "push_bind"  # push_bind | push_connect | pub_bind
    topic: str = ""
    message_format: str = "json"

    @property
    def destination_label(self) -> str:
        """Short display string for the sink destination."""
        if self.type == "delta":
            return self.table or "(no table)"
        if self.type == "file":
            return f"{self.volume_path} ({self.file_format})"
        if self.type == "zeromq":
            return f"{self.endpoint} [{self.zmq_pattern}]"
        return self.type


# ---------------------------------------------------------------------------
# Job models
# ---------------------------------------------------------------------------

class JobCreate(BaseModel):
    name: str
    generator: str
    distributions: dict[str, FieldDistribution] = Field(default_factory=dict)
    sink: SinkConfig = Field(default_factory=SinkConfig)
    mode: str = "batch"
    rows_per_batch: int = 1000
    interval_seconds: int = 60
    bindings: dict[str, FieldBinding] = Field(default_factory=dict)


class JobStatus(BaseModel):
    id: str
    name: str
    generator_name: str
    distributions: dict[str, FieldDistribution]
    sink: SinkConfig
    mode: str
    rows_per_batch: int
    interval_seconds: int
    status: str
    total_rows_written: int = 0
    batches_completed: int = 0
    created_at: datetime
    last_run_at: Optional[datetime] = None
    error_message: Optional[str] = None
    bindings: dict[str, FieldBinding] = Field(default_factory=dict)


class GenerationJob:
    """Internal mutable job state — kept in memory and synced to Lakebase."""

    def __init__(self, cfg: JobCreate) -> None:
        self.id: str = uuid.uuid4().hex[:12]
        self.name: str = cfg.name
        self.generator_name: str = cfg.generator
        self.distributions: dict[str, FieldDistribution] = cfg.distributions
        self.sink: SinkConfig = cfg.sink
        self.mode: str = cfg.mode
        self.rows_per_batch: int = cfg.rows_per_batch
        self.interval_seconds: int = cfg.interval_seconds
        self.bindings: dict[str, FieldBinding] = cfg.bindings
        self.status: str = "created"
        self.total_rows_written: int = 0
        self.batches_completed: int = 0
        self.created_at: datetime = datetime.utcnow()
        self.last_run_at: Optional[datetime] = None
        self.error_message: Optional[str] = None
        self.logs: list[str] = []

    @classmethod
    def from_row(cls, row: dict) -> "GenerationJob":
        """Reconstruct from a Lakebase DB row dict."""
        obj = cls.__new__(cls)
        obj.id = row["id"]
        obj.name = row["name"]
        obj.generator_name = row["generator_name"]

        raw_dists: dict = row.get("distributions") or {}
        obj.distributions = {k: FieldDistribution(**v) for k, v in raw_dists.items()}

        raw_bindings: dict = row.get("bindings") or {}
        obj.bindings = {k: FieldBinding(**v) for k, v in raw_bindings.items()}

        # Sink config — handle rows written before sink was introduced (default to delta)
        raw_sink: dict = row.get("sink_config") or {}
        if not raw_sink and row.get("output_table"):
            raw_sink = {"type": "delta", "table": row["output_table"]}
        obj.sink = SinkConfig(**raw_sink) if raw_sink else SinkConfig()

        obj.mode = row["mode"]
        obj.rows_per_batch = row["rows_per_batch"]
        obj.interval_seconds = row["interval_seconds"]

        stored_status = row.get("status", "stopped")
        obj.status = "stopped" if stored_status == "running" else stored_status

        obj.total_rows_written = row.get("total_rows_written", 0)
        obj.batches_completed = row.get("batches_completed", 0)
        obj.created_at = row.get("created_at") or datetime.utcnow()
        obj.last_run_at = row.get("last_run_at")
        obj.error_message = row.get("error_message")
        obj.logs = []
        return obj

    def add_log(self, message: str) -> None:
        ts = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
        entry = f"[{ts}] {message}"
        self.logs.append(entry)
        if len(self.logs) > 100:
            self.logs = self.logs[-100:]

    def to_status(self) -> JobStatus:
        return JobStatus(
            id=self.id,
            name=self.name,
            generator_name=self.generator_name,
            distributions=self.distributions,
            sink=self.sink,
            mode=self.mode,
            rows_per_batch=self.rows_per_batch,
            interval_seconds=self.interval_seconds,
            status=self.status,
            total_rows_written=self.total_rows_written,
            batches_completed=self.batches_completed,
            created_at=self.created_at,
            last_run_at=self.last_run_at,
            error_message=self.error_message,
            bindings=self.bindings,
        )
