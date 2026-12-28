"""The ``audio-video-tools`` MCP server over Streamable HTTP. Refusals and known failures come
back as readable tool errors (``isError: true``), never a 500 or a hang."""
from __future__ import annotations

import logging

from fastapi.concurrency import run_in_threadpool

from .. import ffmpeg, paths, veo_jobs
from . import tools

log = logging.getLogger("aw_apps.audio-video-tools")

SERVER_NAME = "audio-video-tools"
SERVER_VERSION = "1.0.0"

_KNOWN_ERRORS = (paths.PathError, ffmpeg.FfmpegMissing, ffmpeg.ProbeError, tools.ToolError, veo_jobs.VeoError)


def _result(req_id, text: str, is_error: bool) -> dict:
    return {"jsonrpc": "2.0", "id": req_id,
            "result": {"content": [{"type": "text", "text": text}], "isError": is_error}}


async def handle_request(request: dict) -> dict | None:
    method = request.get("method", "")
    req_id = request.get("id")

    if method == "initialize":
        return {"jsonrpc": "2.0", "id": req_id,
                "result": {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}},
                           "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION}}}
    if method == "notifications/initialized":
        return None
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": tools.TOOLS}}
    if method != "tools/call":
        return {"jsonrpc": "2.0", "id": req_id,
                "error": {"code": -32601, "message": f"Unknown method: {method}"}}

    params = request.get("params") or {}
    name = params.get("name", "")
    args = params.get("arguments") or {}
    handler = tools.HANDLERS.get(name)
    if not handler:
        return _result(req_id, f"Unknown tool: {name}", True)
    try:
        # Handlers block (ffprobe, job polling): never run them on the event loop.
        text = await run_in_threadpool(handler, args)
    except _KNOWN_ERRORS as exc:
        return _result(req_id, str(exc), True)
    except Exception as exc:  # noqa: BLE001 - last resort, must not 500 the route
        log.exception("audio-video-tools MCP tool %s failed", name)
        return _result(req_id, f"{name} failed: {exc}", True)
    return _result(req_id, text, False)
