"""Backend sub-app mounted at ``/api/apps/audio-video-tools`` behind IdentityGuard."""
from __future__ import annotations

from fastapi import Body, FastAPI, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from . import ffmpeg, mcp_config


def build_routes(ctx=None) -> FastAPI:
    app = FastAPI(title="audio-video-tools")

    @app.get("/doctor/ffmpeg")
    async def doctor_ffmpeg() -> dict:
        """``contributes.doctor`` check: the pinned ffmpeg and ffprobe exist and run."""
        try:
            version = await run_in_threadpool(ffmpeg.version)
            ffmpeg.binary("ffprobe")
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "detail": str(exc)}
        return {"ok": bool(version), "detail": version or "ffmpeg -version printed nothing"}

    @app.get("/mcp.json")
    async def mcp_json() -> dict:
        return {"mcpServers": mcp_config.build_mcp_servers()}

    @app.post("/mcp")
    async def mcp_post(data: dict | list = Body(...)):
        from .mcp.http_handler import handle_request

        messages = data if isinstance(data, list) else [data]
        responses = [r for r in [await handle_request(m) for m in messages] if r is not None]
        if not responses:
            return Response(status_code=202)
        return JSONResponse(responses if isinstance(data, list) else responses[0])

    @app.get("/mcp")
    async def mcp_get():
        return Response(status_code=405)

    return app
