"""
MCP transport implementations.

Two transports are provided so the server works with the widest range of clients:

  1. SSE transport  (GET /mcp/sse + POST /mcp/message)
     ──────────────────────────────────────────────────
     The original MCP transport from the 2024-11-05 spec.
     Supported by: Databricks AI Playground, most MCP clients.

     Flow:
       a. Client connects to GET /mcp/sse → receives an SSE stream.
       b. The *first* SSE event tells the client where to POST requests:
            event: endpoint
            data: /mcp/message?sessionId=<uuid>
       c. Client sends JSON-RPC requests to POST /mcp/message?sessionId=<uuid>.
       d. Server delivers JSON-RPC responses back via the SSE stream as plain
          `data:` events.

  2. Streamable HTTP transport  (POST /mcp)
     ──────────────────────────────────────
     The newer single-endpoint transport (2025-03-26 spec update).
     Supported by: Claude Desktop (remote server config), Cursor, newer clients.

     Flow:
       a. Client POSTs a JSON-RPC request to /mcp.
       b. Server returns:
            - A plain JSON response for single-request/response pairs.
            - An SSE stream for batch requests or server-initiated messages.

Both transports share the same protocol.handle_request() handler, so
adding a new tool or method only requires changes to protocol.py / tools.py.
"""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from typing import AsyncGenerator

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

logger = logging.getLogger(__name__)

# Session store: session_id → asyncio.Queue of outbound SSE messages
_sessions: dict[str, asyncio.Queue] = {}


# ---------------------------------------------------------------------------
# Transport 1 — SSE  (GET /mcp/sse  +  POST /mcp/message)
# ---------------------------------------------------------------------------

async def sse_connect(request: Request) -> StreamingResponse:
    """
    SSE endpoint.  Client connects here to open a persistent channel.
    The first event delivers the POST URL for sending JSON-RPC requests.
    """
    session_id = uuid.uuid4().hex
    queue: asyncio.Queue = asyncio.Queue()
    _sessions[session_id] = queue

    logger.info("MCP SSE session opened: %s", session_id)

    return StreamingResponse(
        _sse_generator(session_id, queue, request),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",   # disable nginx buffering
            "Connection": "keep-alive",
        },
    )


async def _sse_generator(
    session_id: str,
    queue: asyncio.Queue,
    request: Request,
) -> AsyncGenerator[bytes, None]:
    """Yield SSE frames until the client disconnects or the session ends."""
    try:
        # Tell the client where to POST its JSON-RPC messages
        endpoint_path = f"/mcp/message?sessionId={session_id}"
        yield f"event: endpoint\ndata: {endpoint_path}\n\n".encode()

        while True:
            # Poll for disconnection *and* queue messages concurrently
            try:
                message = await asyncio.wait_for(queue.get(), timeout=15.0)
            except asyncio.TimeoutError:
                # Send a keepalive comment so proxies don't close the connection
                yield b": keepalive\n\n"
                if await request.is_disconnected():
                    logger.info("MCP SSE client disconnected: %s", session_id)
                    break
                continue

            if message is None:   # explicit shutdown signal
                break

            frame = f"data: {json.dumps(message, default=str)}\n\n"
            yield frame.encode()

    finally:
        _sessions.pop(session_id, None)
        logger.info("MCP SSE session closed: %s", session_id)


async def sse_message(request: Request) -> Response:
    """
    Receive a JSON-RPC request from the MCP client and route the response
    back through the SSE stream for that session.
    """
    from src.mcp.protocol import handle_request

    session_id = request.query_params.get("sessionId", "")
    if session_id not in _sessions:
        return JSONResponse(
            {"error": f"Unknown session '{session_id}'. Open /mcp/sse first."},
            status_code=400,
        )

    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body."}, status_code=400)

    queue = _sessions[session_id]

    # Handle batches (list) or single requests
    requests = body if isinstance(body, list) else [body]
    for req in requests:
        response = await handle_request(req)
        if response is not None:   # None == notification, no response needed
            await queue.put(response)

    return Response(status_code=202)   # Accepted — response comes via SSE


# ---------------------------------------------------------------------------
# Transport 2 — Streamable HTTP  (POST /mcp)
# ---------------------------------------------------------------------------

async def streamable_http(request: Request) -> Response:
    """
    Single-endpoint transport.  Handles both plain JSON and SSE responses.

    - Single request  → plain JSON response (most common case)
    - Batch request   → SSE stream with one `data:` frame per response
    - Notification    → 204 No Content
    """
    from src.mcp.protocol import handle_request

    # Negotiate: if client accepts SSE, stream; otherwise return JSON
    accept = request.headers.get("accept", "")
    wants_sse = "text/event-stream" in accept

    try:
        body = await request.json()
    except Exception:
        return JSONResponse(
            {"jsonrpc": "2.0", "id": None,
             "error": {"code": -32700, "message": "Parse error: invalid JSON"}},
            status_code=400,
        )

    is_batch = isinstance(body, list)
    requests = body if is_batch else [body]

    # Collect all responses
    responses = []
    for req in requests:
        resp = await handle_request(req)
        if resp is not None:
            responses.append(resp)

    # No responses (all notifications)
    if not responses:
        return Response(status_code=204)

    # Batch or SSE-requested — stream responses
    if is_batch or wants_sse:
        return StreamingResponse(
            _http_sse_stream(responses),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache"},
        )

    # Single request — return plain JSON
    return JSONResponse(responses[0])


async def _http_sse_stream(responses: list[dict]) -> AsyncGenerator[bytes, None]:
    for resp in responses:
        yield f"data: {json.dumps(resp, default=str)}\n\n".encode()
    yield b"data: [DONE]\n\n"
