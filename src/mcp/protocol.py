"""
MCP JSON-RPC 2.0 protocol handler.

Implements the MCP specification (2024-11-05) — receives a parsed
JSON-RPC request dict, dispatches to the appropriate tool/resource
handler, and returns a JSON-RPC response dict.

This layer knows nothing about the transport (SSE vs HTTP);
the transport layer feeds requests in and receives responses out.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

logger = logging.getLogger(__name__)

MCP_PROTOCOL_VERSION = "2024-11-05"

SERVER_INFO = {
    "name":    "data-generator",
    "version": "1.0.0",
}

CAPABILITIES = {
    "tools":     {"listChanged": False},
    "resources": {},
    "prompts":   {"listChanged": False},
}

# ---------------------------------------------------------------------------
# Tool registry — name → (schema, handler coroutine or sync fn)
# ---------------------------------------------------------------------------

# Tool input schemas (JSON Schema subset)
TOOL_DEFINITIONS = [
    {
        "name": "list_generators",
        "description": (
            "List all available data generator configurations (data source templates). "
            "Returns name, description, and field count for each."
        ),
        "inputSchema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "get_generator_schema",
        "description": (
            "Get the full schema for a specific generator, including all fields "
            "and their default distributions."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "generator_name": {
                    "type":        "string",
                    "description": "Name of the generator (from list_generators)",
                },
            },
            "required": ["generator_name"],
        },
    },
    {
        "name": "preview_generator",
        "description": (
            "Generate a small in-memory data preview (up to 50 rows) without "
            "creating a job or writing anywhere. Useful for validating field "
            "distributions before committing to a job."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "generator_name": {
                    "type":        "string",
                    "description": "Name of the generator to preview",
                },
                "n_rows": {
                    "type":        "integer",
                    "description": "Number of rows to generate (1–50, default 10)",
                    "default":     10,
                },
                "distributions": {
                    "type":        "object",
                    "description": "Optional field-level distribution overrides",
                    "additionalProperties": True,
                },
            },
            "required": ["generator_name"],
        },
    },
    {
        "name": "profile_table",
        "description": (
            "Profile an existing Unity Catalog table (catalog.schema.table) to "
            "automatically generate a matching data generator config. "
            "Samples up to sample_size rows and infers the best distribution "
            "for every column. Optionally saves the result as a new generator config."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "table": {
                    "type":        "string",
                    "description": "Fully-qualified table name: catalog.schema.table",
                },
                "sample_size": {
                    "type":        "integer",
                    "description": "Rows to sample for profiling (default 50000)",
                    "default":     50000,
                },
                "save_as": {
                    "type":        "string",
                    "description": (
                        "If provided, saves the generated config under this name so "
                        "it immediately appears in the generator list."
                    ),
                },
            },
            "required": ["table"],
        },
    },
    {
        "name": "export_configs",
        "description": (
            "Export generator configs as a portable JSON bundle. "
            "Returns the bundle dict — pass it to import_configs on another instance "
            "to replicate the same configs (e.g. prod → staging)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "names": {
                    "type":        "array",
                    "items":       {"type": "string"},
                    "description": "Config names to export. Omit to export all.",
                },
            },
            "required": [],
        },
    },
    {
        "name": "import_configs",
        "description": (
            "Import generator configs from a bundle previously returned by export_configs. "
            "Use conflict_resolution to control what happens when a config already exists."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "bundle": {
                    "type":        "object",
                    "description": "The bundle object returned by export_configs",
                    "additionalProperties": True,
                },
                "conflict_resolution": {
                    "type":        "string",
                    "enum":        ["skip", "overwrite", "rename"],
                    "description": (
                        "skip — leave existing configs untouched (default); "
                        "overwrite — replace existing; "
                        "rename — import as name_2, name_3, …"
                    ),
                    "default": "skip",
                },
            },
            "required": ["bundle"],
        },
    },
    {
        "name": "list_jobs",
        "description": "List all data generation jobs and their current status.",
        "inputSchema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "get_job_status",
        "description": "Get detailed status and the last 20 log lines for a specific job.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "Job ID from list_jobs"},
            },
            "required": ["job_id"],
        },
    },
    {
        "name": "create_job",
        "description": (
            "Create and (optionally) start a data generation job. "
            "Supports Delta table, UC Volume file, and ZeroMQ sinks. "
            "Use batch mode for periodic generation; continuous mode for "
            "sustained streaming as fast as the interval allows."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {
                    "type":        "string",
                    "description": "Descriptive name for the job",
                },
                "generator": {
                    "type":        "string",
                    "description": "Generator name (from list_generators)",
                },
                "sink_type": {
                    "type":        "string",
                    "enum":        ["delta", "file", "zeromq"],
                    "description": "Output destination type (default: delta)",
                    "default":     "delta",
                },
                "delta_table": {
                    "type":        "string",
                    "description": "For delta sink: catalog.schema.table_name",
                },
                "volume_path": {
                    "type":        "string",
                    "description": "For file sink: /Volumes/catalog/schema/volume/path",
                },
                "file_format": {
                    "type":        "string",
                    "enum":        ["json", "csv", "txt"],
                    "description": "For file sink: file format (default: json)",
                    "default":     "json",
                },
                "zmq_endpoint": {
                    "type":        "string",
                    "description": "For zeromq sink: tcp://*:5555",
                },
                "mode": {
                    "type":        "string",
                    "enum":        ["batch", "continuous"],
                    "description": "batch — one run per interval; continuous — run repeatedly",
                    "default":     "batch",
                },
                "rows_per_batch": {
                    "type":        "integer",
                    "description": "Rows to generate each run (default: 1000)",
                    "default":     1000,
                },
                "interval_seconds": {
                    "type":        "integer",
                    "description": "Seconds between runs (default: 60)",
                    "default":     60,
                },
                "distributions": {
                    "type":        "object",
                    "description": "Optional per-field distribution overrides",
                    "additionalProperties": True,
                },
                "auto_start": {
                    "type":        "boolean",
                    "description": "Start the job immediately after creation (default: true)",
                    "default":     True,
                },
            },
            "required": ["name", "generator"],
        },
    },
    {
        "name": "stop_job",
        "description": "Stop a running data generation job.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "Job ID to stop"},
            },
            "required": ["job_id"],
        },
    },
    {
        "name": "delete_job",
        "description": "Permanently delete a data generation job.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "Job ID to delete"},
            },
            "required": ["job_id"],
        },
    },
]

# Prompt definitions — pre-built prompt templates for common workflows
PROMPT_DEFINITIONS = [
    {
        "name":        "setup_data_pipeline",
        "description": "Guide through setting up a complete data generation pipeline for a given use case",
        "arguments": [
            {
                "name":        "use_case",
                "description": "Describe what kind of data you want to generate (e.g. 'IoT sensor readings for a smart factory')",
                "required":    True,
            },
            {
                "name":        "output_table",
                "description": "Target Delta table name (catalog.schema.table)",
                "required":    False,
            },
        ],
    },
    {
        "name":        "profile_and_replicate",
        "description": "Profile an existing table and set up a job to generate similar data in a different location",
        "arguments": [
            {
                "name":        "source_table",
                "description": "Fully-qualified source table to profile (catalog.schema.table)",
                "required":    True,
            },
            {
                "name":        "target_table",
                "description": "Fully-qualified target table for the generated data",
                "required":    True,
            },
        ],
    },
    {
        "name":        "export_for_staging",
        "description": "Export all or selected configs from this instance for import into a staging instance",
        "arguments": [
            {
                "name":        "config_names",
                "description": "Comma-separated config names to export, or leave blank for all",
                "required":    False,
            },
        ],
    },
]


# ---------------------------------------------------------------------------
# Request dispatcher
# ---------------------------------------------------------------------------

async def handle_request(request: dict) -> dict:
    """
    Process a single JSON-RPC 2.0 request and return a response dict.

    Notifications (no 'id') are processed but return None.
    """
    req_id  = request.get("id")
    method  = request.get("method", "")
    params  = request.get("params") or {}

    try:
        result = await _dispatch(method, params)
    except ValueError as exc:
        # Tool-level errors (bad input) → error result, not JSON-RPC error
        if method == "tools/call":
            return _ok(req_id, {
                "content": [{"type": "text", "text": f"Error: {exc}"}],
                "isError": True,
            })
        return _err(req_id, -32602, str(exc))
    except Exception as exc:
        logger.exception("Unhandled error in MCP request method=%s", method)
        return _err(req_id, -32603, f"Internal error: {exc}")

    if req_id is None:
        return None   # notification — no response needed
    return _ok(req_id, result)


async def _dispatch(method: str, params: dict) -> Any:
    """Route a method to its handler."""
    from src.mcp import tools as T

    # --- Lifecycle ---
    if method == "initialize":
        return {
            "protocolVersion": MCP_PROTOCOL_VERSION,
            "serverInfo":      SERVER_INFO,
            "capabilities":    CAPABILITIES,
        }

    if method == "initialized":
        return {}   # notification acknowledgement

    if method == "ping":
        return {}

    # --- Tools ---
    if method == "tools/list":
        return {"tools": TOOL_DEFINITIONS}

    if method == "tools/call":
        tool_name = params.get("name", "")
        arguments = params.get("arguments") or {}
        result    = await _call_tool(tool_name, arguments)
        import json as _json
        text = _json.dumps(result, indent=2, default=str)
        return {
            "content": [{"type": "text", "text": text}],
            "isError": False,
        }

    # --- Prompts ---
    if method == "prompts/list":
        return {"prompts": PROMPT_DEFINITIONS}

    if method == "prompts/get":
        return _get_prompt(params.get("name", ""), params.get("arguments") or {})

    # --- Resources (minimal stub) ---
    if method == "resources/list":
        return {"resources": []}

    raise ValueError(f"Method not found: {method}")


async def _call_tool(name: str, arguments: dict) -> dict:
    """Dispatch a tool call to the appropriate tool function."""
    from src.mcp import tools as T

    sync_tools = {
        "list_generators":   lambda a: T.list_generators(),
        "get_generator_schema": lambda a: T.get_generator_schema(**a),
        "preview_generator": lambda a: T.preview_generator(**a),
        "export_configs":    lambda a: T.export_configs(names=a.get("names")),
        "import_configs":    lambda a: T.import_configs(
            bundle=a["bundle"],
            conflict_resolution=a.get("conflict_resolution", "skip"),
        ),
        "list_jobs":         lambda a: T.list_jobs_tool(),
        "get_job_status":    lambda a: T.get_job_status_tool(**a),
        "create_job":        lambda a: T.create_job_tool(**a),
        "stop_job":          lambda a: T.stop_job_tool(**a),
        "delete_job":        lambda a: T.delete_job_tool(**a),
    }

    async_tools = {
        "profile_table": lambda a: T.profile_table(**a),
    }

    if name in async_tools:
        return await async_tools[name](arguments)

    if name in sync_tools:
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, sync_tools[name], arguments)

    raise ValueError(
        f"Unknown tool: '{name}'. "
        f"Available tools: {sorted(list(sync_tools) + list(async_tools))}"
    )


def _get_prompt(name: str, arguments: dict) -> dict:
    """Return a prompt template filled with user arguments."""
    if name == "setup_data_pipeline":
        use_case = arguments.get("use_case", "")
        output   = arguments.get("output_table", "catalog.schema.generated_data")
        return {
            "description": "Data pipeline setup workflow",
            "messages": [
                {
                    "role":    "user",
                    "content": {
                        "type": "text",
                        "text": (
                            f"I need to set up a data generation pipeline for: {use_case}\n\n"
                            f"Target output table: {output}\n\n"
                            "Please:\n"
                            "1. Use list_generators to show me the available generator templates\n"
                            "2. Pick the most relevant one (or suggest profiling an existing table if none fit)\n"
                            "3. Use preview_generator to show me a sample of what the data will look like\n"
                            "4. Create and start a job writing to the target table\n"
                            "5. Confirm the job is running with get_job_status"
                        ),
                    },
                }
            ],
        }

    if name == "profile_and_replicate":
        src = arguments.get("source_table", "")
        tgt = arguments.get("target_table", "")
        return {
            "description": "Profile source table and replicate",
            "messages": [
                {
                    "role":    "user",
                    "content": {
                        "type": "text",
                        "text": (
                            f"Profile the existing table `{src}` and set up a job to generate "
                            f"similar synthetic data into `{tgt}`.\n\n"
                            "Steps:\n"
                            f"1. Call profile_table with table='{src}' and save_as='<suitable_name>'\n"
                            "2. Show me the inferred distributions and field count\n"
                            "3. Use preview_generator to confirm the data looks right\n"
                            f"4. Create a batch job writing to '{tgt}' with 1000 rows/60s\n"
                            "5. Confirm it's running"
                        ),
                    },
                }
            ],
        }

    if name == "export_for_staging":
        names = arguments.get("config_names", "")
        names_arg = f"names=[{', '.join(repr(n.strip()) for n in names.split(',') if n.strip())}]" if names else ""
        return {
            "description": "Export configs for staging",
            "messages": [
                {
                    "role":    "user",
                    "content": {
                        "type": "text",
                        "text": (
                            f"Export generator configs from this instance.\n\n"
                            f"{'Export only: ' + names if names else 'Export all configs.'}\n\n"
                            "Steps:\n"
                            f"1. Call export_configs({names_arg}) and show me the bundle\n"
                            "2. Explain how to import this bundle into a staging instance "
                            "using import_configs"
                        ),
                    },
                }
            ],
        }

    raise ValueError(f"Prompt '{name}' not found.")


# ---------------------------------------------------------------------------
# JSON-RPC helpers
# ---------------------------------------------------------------------------

def _ok(req_id: Any, result: Any) -> dict:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _err(req_id: Any, code: int, message: str) -> dict:
    return {
        "jsonrpc": "2.0",
        "id":      req_id,
        "error":   {"code": code, "message": message},
    }
