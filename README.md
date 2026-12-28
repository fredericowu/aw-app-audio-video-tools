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
- Agents (`contributes.agents`, seeded once at install, never overwritten): `audio-video` (default, ffmpeg-only work) and `audio-video-matting` (recommends RVM or MODNet on the original video; other matting models are the user's choice). Both use the `audio-video-tools-config` agent config, whose only MCP server is the app-declared gateway profile `audio-video-tools` (the 15 `av_*` tools, nothing else); workspace access is on for `.tmp/` paths, no GitHub, no docker. System prompts: `prompts/*.md`.
- Tests: `python -m pytest tests` (real ffmpeg, installed by the test session when missing).
- ffmpeg licence: GPL. The upstream licence text and source pointer ship inside each mirrored archive.

## Agent naming and the Veo extension point

Model-specific agents are named `audio-video-<model>` (`audio-video-matting` today). An `audio-video-veo`
agent (Google Veo generation) is **not wired**: no Veo API credential exists in this workspace, and the
app never reads or prints one. Veo is currently reachable only through the browser recipe in the
`aw-google-flow` skill. To add it once a credential is provisioned:

1. Store the key in the workspace secret store (`aw-secrets`); never in `aw-app.json` or a prompt.
2. Add `prompts/audio-video-veo.md` and an `audio-video-veo` entry under `contributes.agents.agents`
   with `agent_config_slug` pointing at a config that can reach the Veo tool (a new config, or an
   extra MCP server on this one).
3. Extend `tests/test_agents_manifest.py` (it already checks every agent's prompt file and config).
