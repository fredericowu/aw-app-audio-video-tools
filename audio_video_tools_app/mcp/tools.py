"""MCP tool table: schemas (``TOOLS``) and handlers (``HANDLERS``: args dict -> JSON text)."""
from __future__ import annotations

import json
from collections.abc import Callable

from .. import ffmpeg, paths, settings

_config_resolver: Callable[[], dict] = lambda: {}  # noqa: E731


def set_config_resolver(resolver: Callable[[], dict]) -> None:
    global _config_resolver
    _config_resolver = resolver


def limits() -> dict:
    try:
        return settings.resolve(_config_resolver() or {})
    except Exception:  # noqa: BLE001
        return dict(settings.DEFAULTS)


class ToolError(Exception):
    """A caller mistake that is not a path problem (bad argument)."""


def _dump(obj) -> str:
    return json.dumps(obj, indent=2, default=str)


def av_info(_args: dict) -> str:
    rs = paths.roots()
    return _dump({
        "ffmpeg": ffmpeg.version(),
        "read_roots": rs["read"],
        "write_roots": rs["write"],
        "limits": limits(),
        "running_jobs": [],
    })


def av_probe(args: dict) -> str:
    real = paths.resolve_input(args.get("path"), "path")
    doc = ffmpeg.probe(real)
    return _dump({"path": real, "summary": ffmpeg.summarize(doc), "ffprobe": doc})


_PATH_NOTE = ("Absolute paths only, under the workspace .tmp/ or a mapped folder (writes: .tmp/ "
              "or a read-write mapped folder). Anything else is refused with path_not_allowed.")

TOOLS: list[dict] = [
    {"name": "av_info",
     "description": "ffmpeg version, the roots paths may live under (read and write), the job "
                    "limits and the jobs currently running. " + _PATH_NOTE,
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "av_probe",
     "description": "ffprobe a media file: returns format + streams JSON and a one-line summary "
                    "(codecs, size, fps, duration). " + _PATH_NOTE,
     "inputSchema": {"type": "object", "properties": {
         "path": {"type": "string", "description": "Absolute path of the media file."}},
         "required": ["path"]}},
]

HANDLERS: dict[str, Callable[[dict], str]] = {"av_info": av_info, "av_probe": av_probe}
