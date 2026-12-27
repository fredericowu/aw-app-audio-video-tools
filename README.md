# aw-app-audio-video-tools

Tier-1 aw-workspace app that gives agents ffmpeg-based audio/video tools over MCP (`av_*`).

- A pinned static ffmpeg + ffprobe (`ffmpeg.lock.json`, sha256-verified) is installed by
  `scripts/install_ffmpeg.sh` into `$AW_WORKSPACE_HOME/data/audio-video-tools/ffmpeg/` and linked
  as `aw-ffmpeg` / `aw-ffprobe`. The binaries are mirrored as assets of the `ffmpeg-static-<ver>`
  release of this repo (GPLv3 builds by John Van Sickle, unchanged).
- Every caller path goes through `audio_video_tools_app/paths.py`: read under `.tmp/` and mapped
  folders, write under `.tmp/` and read-write mapped folders.
- The MCP server `audio-video-tools` self-registers via `mcp.json` (gitignored) at activate.

Tests: `pip install -r requirements-dev.txt pytest fastapi httpx jsonschema && pytest tests/`
(the e2e tests need ffmpeg: run `bash scripts/install_ffmpeg.sh` first).
