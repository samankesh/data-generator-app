"""
MCP (Model Context Protocol) server — FastAPI router.

Registers all MCP endpoints and the discovery document.
Import and include this router in app.py:

    from src.mcp import router as mcp_router
    app.include_router(mcp_router)

Endpoints
─────────
  GET  /mcp/sse                — SSE transport: open a persistent channel
  POST /mcp/message            — SSE transport: send a JSON-RPC request
  POST /mcp                    — Streamable HTTP transport (single endpoint)
  GET  /.well-known/mcp.json   — Discovery document for auto-configuration

Client configuration examples
──────────────────────────────

  Claude Desktop (~/.claude/claude_desktop_config.json):
    {
      "mcpServers": {
        "data-generator": {
          "url": "https://<app-url>/mcp/sse",
          "type": "sse"
        }
      }
    }

  Cursor (settings.json):
    {
      "mcp": {
        "servers": {
          "data-generator": {
            "url": "https://<app-url>/mcp/sse",
            "transport": "sse"
          }
        }
      }
    }

  Databricks AI Playground:
    Add MCP server URL: https://<app-url>/mcp/sse

Module layout
─────────────
  __init__.py   — this file; FastAPI router and endpoint wiring
  transport.py  — SSE session management and Streamable HTTP transport
  protocol.py   — MCP JSON-RPC protocol handler and tool registry
  tools.py      — Tool implementations (delegates to existing app logic)
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from src.mcp.transport import sse_connect, sse_message, streamable_http

logger = logging.getLogger(__name__)

router = APIRouter(tags=["mcp"])


# ---------------------------------------------------------------------------
# Transport 1 — SSE  (widely supported, recommended for most clients)
# ---------------------------------------------------------------------------

@router.get("/mcp/sse")
async def mcp_sse_endpoint(request: Request):
    """
    Open an SSE channel for MCP communication.

    The first event delivers the POST URL for sending JSON-RPC requests.
    Keep this connection alive for the duration of your session.
    """
    return await sse_connect(request)


@router.post("/mcp/message")
async def mcp_sse_message(request: Request):
    """
    Receive a JSON-RPC message from an MCP client using the SSE transport.

    Requires ?sessionId=<id> matching an active /mcp/sse connection.
    Responses are delivered asynchronously via the SSE stream.
    """
    return await sse_message(request)


# ---------------------------------------------------------------------------
# Transport 2 — Streamable HTTP  (Claude Desktop, Cursor, newer clients)
# ---------------------------------------------------------------------------

@router.post("/mcp")
async def mcp_http_endpoint(request: Request):
    """
    Streamable HTTP transport endpoint.

    Accepts a JSON-RPC request (or batch array) and returns either a
    plain JSON response or an SSE stream, depending on the Accept header
    and whether the request is a batch.
    """
    return await streamable_http(request)


# ---------------------------------------------------------------------------
# Discovery document
# ---------------------------------------------------------------------------

@router.get("/.well-known/mcp.json")
async def mcp_discovery(request: Request):
    """
    MCP server discovery document.

    Clients and tools can fetch this to auto-configure the MCP server.
    """
    base_url = str(request.base_url).rstrip("/")
    return JSONResponse({
        "name":              "data-generator",
        "version":           "1.0.0",
        "description":       (
            "Data Generator MCP Server — profile tables, manage data generator "
            "configs, create and monitor synthetic data generation jobs."
        ),
        "protocol_version":  "2024-11-05",
        "transports": {
            "sse": {
                "url":         f"{base_url}/mcp/sse",
                "message_url": f"{base_url}/mcp/message",
            },
            "http": {
                "url": f"{base_url}/mcp",
            },
        },
        "capabilities": {
            "tools":   True,
            "prompts": True,
        },
        "tools_count":   11,
        "prompts_count":  3,
    })
