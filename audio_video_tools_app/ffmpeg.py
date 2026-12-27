"""Locating the pinned static binaries and running ffprobe."""
from __future__ import annotations

import json
import os
import platform
import subprocess
from pathlib import Path

from . import paths

PROTOCOL_WHITELIST = "file"
# Plain containers, audio files and still images. Playlist/script demuxers (hls, dash, sdp,
# concat as an input format, ...) are deliberately absent.
FORMAT_WHITELIST = ",".join([
    "mov", "mp4", "m4a", "3gp", "3g2", "mj2", "matroska", "webm", "avi", "mp3", "wav", "flac",
    "ogg", "aac", "gif", "image2", "png_pipe", "jpeg_pipe", "webp_pipe", "bmp_pipe",
])
PROBE_TIMEOUT_S = 30
_ARCH = {"x86_64": "x86_64", "amd64": "x86_64", "aarch64": "aarch64", "arm64": "aarch64"}
LOCK = Path(__file__).resolve().parent.parent / "ffmpeg.lock.json"


class FfmpegMissing(Exception):
    pass


class ProbeError(Exception):
    pass


def lock() -> dict:
    return json.loads(LOCK.read_text(encoding="utf-8"))


def install_dir() -> Path:
    home = os.environ.get("AW_WORKSPACE_HOME") or str(Path.home() / ".aw-workspace")
    arch = _ARCH.get(platform.machine().lower(), platform.machine().lower())
    return Path(home) / "data" / "audio-video-tools" / "ffmpeg" / f"{lock()['ffmpeg_version']}-{arch}"


def binary(name: str) -> str:
    exe = install_dir() / name
    if not os.access(exe, os.X_OK):
        raise FfmpegMissing(
            f"{name} is not installed at {exe}; run `aw-workspace-cli doctor` or reinstall the "
            "audio-video-tools app (scripts/install_ffmpeg.sh)")
    return str(exe)


def version() -> str:
    out = subprocess.run([binary("ffmpeg"), "-version"], capture_output=True, text=True,
                         timeout=PROBE_TIMEOUT_S, check=False).stdout
    return out.splitlines()[0] if out else ""


def probe(real_path: str) -> dict:
    """ffprobe JSON (format + streams) for an already-validated path."""
    argv = [binary("ffprobe"), "-v", "error", "-protocol_whitelist", PROTOCOL_WHITELIST,
            "-format_whitelist", FORMAT_WHITELIST, "-print_format", "json", "-show_format",
            "-show_streams", paths.as_input_arg(real_path)]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=PROBE_TIMEOUT_S, check=False)
    except subprocess.TimeoutExpired as exc:
        raise ProbeError(f"ffprobe timed out after {PROBE_TIMEOUT_S}s") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or "").strip().splitlines()
        raise paths.PathError("format_not_allowed",
                              f"ffprobe could not read {real_path} as an allowed media format: "
                              f"{detail[-1] if detail else 'unknown error'}")
    return json.loads(proc.stdout or "{}")


def summarize(doc: dict) -> str:
    """One line: container, duration and each stream."""
    fmt = doc.get("format") or {}
    parts = []
    for s in doc.get("streams") or []:
        if s.get("codec_type") == "video":
            parts.append(f"video {s.get('codec_name')} {s.get('width')}x{s.get('height')} "
                         f"@{s.get('avg_frame_rate')}")
        elif s.get("codec_type") == "audio":
            parts.append(f"audio {s.get('codec_name')} {s.get('sample_rate')}Hz x{s.get('channels')}")
        else:
            parts.append(str(s.get("codec_type")))
    dur = fmt.get("duration")
    head = f"{fmt.get('format_name')} {float(dur):.3f}s" if dur else str(fmt.get("format_name"))
    return head + " | " + "; ".join(parts) if parts else head
