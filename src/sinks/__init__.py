"""Sink factory and schema registry."""
from __future__ import annotations

from typing import TYPE_CHECKING

from src.sinks.base import BaseSink

if TYPE_CHECKING:
    from src.models import SinkConfig


# ---------------------------------------------------------------------------
# Metadata — consumed by /api/schema/sinks and the UI
# ---------------------------------------------------------------------------

SINK_SCHEMA: dict[str, dict] = {
    "delta": {
        "label": "Delta Table",
        "icon": "Δ",
        "description": (
            "Append each batch to a Databricks Delta table via Spark (Databricks Connect). "
            "The table is created automatically on first write with mergeSchema=true."
        ),
        "params": {
            "table": {
                "type": "string",
                "required": True,
                "placeholder": "catalog.schema.table_name",
                "description": "Fully-qualified Delta table (catalog.schema.table)",
            },
        },
    },
    "file": {
        "label": "UC Volume File",
        "icon": "📁",
        "description": (
            "Write each batch as a new file into a Unity Catalog Volume path. "
            "Files are named <generator>_<timestamp>_<batch>.<ext>. "
            "Ideal for simulating Auto Loader landing zones — no Spark required."
        ),
        "params": {
            "volume_path": {
                "type": "string",
                "required": True,
                "placeholder": "/Volumes/main/landing/raw/sensor_data",
                "description": "UC Volume path where files are dropped (direct filesystem access)",
            },
            "file_format": {
                "type": "enum",
                "options": ["json", "csv", "txt"],
                "default": "json",
                "description": "json = NDJSON (Auto Loader compatible), csv = with header, txt = tab-delimited",
            },
        },
    },
    "zeromq": {
        "label": "ZeroMQ",
        "icon": "⚡",
        "description": (
            "Publish each row as a ZeroMQ message for real-time streaming consumers. "
            "Supports PUSH/PULL (work distribution) and PUB/SUB (broadcast) patterns. "
            "Requires pyzmq on both producer and consumer."
        ),
        "params": {
            "endpoint": {
                "type": "string",
                "required": True,
                "placeholder": "tcp://*:5555",
                "description": "ZeroMQ endpoint. tcp://*:PORT to bind; tcp://host:PORT to connect.",
            },
            "zmq_pattern": {
                "type": "enum",
                "options": ["push_bind", "push_connect", "pub_bind"],
                "default": "push_bind",
                "option_labels": {
                    "push_bind":    "PUSH bind  — generator binds, consumers connect as PULL",
                    "push_connect": "PUSH connect — generator connects to a remote PULL server",
                    "pub_bind":     "PUB bind   — generator broadcasts, consumers subscribe",
                },
                "description": "Socket pattern determining how producer and consumer connect.",
            },
            "topic": {
                "type": "string",
                "default": "",
                "placeholder": "sensor.raw",
                "description": "Topic prefix for pub_bind (empty = no topic filter). Ignored for PUSH patterns.",
            },
            "message_format": {
                "type": "enum",
                "options": ["json"],
                "default": "json",
                "description": "Per-row message encoding (JSON only currently).",
            },
        },
    },
}


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------

def create_sink(config: "SinkConfig", generator_name: str = "") -> BaseSink:
    """Instantiate the correct sink from a SinkConfig."""
    if config.type == "delta":
        from src.sinks.delta import DeltaSink
        return DeltaSink(config.table)

    if config.type == "file":
        from src.sinks.file import FileSink
        return FileSink(config.volume_path, config.file_format, generator_name)

    if config.type == "zeromq":
        from src.sinks.zeromq import ZeroMQSink
        return ZeroMQSink(config.endpoint, config.zmq_pattern, config.topic, config.message_format)

    raise ValueError(
        f"Unknown sink type: {config.type!r}. "
        f"Available: {list(SINK_SCHEMA)}"
    )
