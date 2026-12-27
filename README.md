# aw-app-audio-video-tools

Tier-1 in-process aw-workspace app: 15 `av_*` MCP tools around a pinned static ffmpeg 7.0.2
(probe, transcode, extract audio, mux, trim, concat, scale/crop, overlay and keying, frames
extract and assemble, non-ML background replace) with detached, pollable jobs.

- Install: `aw-workspace-cli marketplace install audio-video-tools`. The app installs `aw-ffmpeg`
  and `aw-ffprobe` itself (`scripts/install_ffmpeg.sh`, sha256-checked from the release
  `ffmpeg-static-7.0.2` of this repo; upstream: johnvansickle.com static builds, GPL).
- Paths: read under the workspace `.tmp/` and mapped folders, write under `.tmp/` and rw mapped
  folders. One resolver (`audio_video_tools_app/paths.py`); ffmpeg gets `-protocol_whitelist file`
  and a `-format_whitelist` of plain containers.
- Jobs: state on disk under `$AW_WORKSPACE_HOME/data/audio-video-tools/jobs/<id>/`; see
  `skills/aw-audio-video-tools/SKILL.md` for the tool reference.
- Skills: `aw-audio-video-tools` (tool reference) and `aw-google-flow` (generating Veo video in Google Flow, then keying it with these tools; `skills/aw-google-flow/SKILL.md`).
- Tests: `python -m pytest tests` (real ffmpeg, installed by the test session when missing).
- ffmpeg licence: GPL. The upstream licence text and source pointer ship inside each mirrored archive.
