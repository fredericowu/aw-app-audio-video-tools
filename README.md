# aw-app-audio-video-tools

Tier-1 in-process aw-workspace app: 18 `av_*` MCP tools around a pinned static ffmpeg 7.0.2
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
- Agents (`contributes.agents`, seeded once at install, never overwritten): `audio-video` (default, ffmpeg-only work), `audio-video-matting` (recommends RVM or MODNet on the original video; other matting models are the user's choice) and `audio-video-veo` (Veo generation). All use the `audio-video-tools-config` agent config, whose only MCP server is the app-declared gateway profile `audio-video-tools` (the 18 `av_*` tools, nothing else); workspace access is on for `.tmp/` paths, no GitHub, no docker. System prompts: `prompts/*.md`.
- Tests: `python -m pytest tests` (real ffmpeg, installed by the test session when missing).
- ffmpeg licence: GPL. The upstream licence text and source pointer ship inside each mirrored archive.

## Veo generation (Gemini API) and the `audio-video-veo` agent

`av_veo_generate` / `av_veo_status` / `av_veo_download` generate video with Veo through the Gemini
API (`generativelanguage.googleapis.com`, long-running operation, polled on demand). A generation
returns a job id; the video is downloaded to an `.mp4` under `.tmp/` or a read-write mapped folder.
Billing is pay-per-use on the API key, separate from Google subscription credits (the Flow UI route in
`aw-google-flow` spends those instead).

- **Credential**: the key is read at call time from this app's secret store, under the name in the
  `gemini_api_key_secret` config field (default `gemini_api_key`; set it through the `gemini_api_key`
  config field). It is never logged, returned or written, and is sent only to `*.googleapis.com`.
  With no key every `av_veo_*` call returns `credential_not_configured` (a tool error, not a crash).
- **Providers**: `audio_video_tools_app/providers/` holds a small registry (`submit` / `poll` / `fetch`).
  Veo is the first provider; a cloud matting provider can register there without reshaping the tools.
- **Agent**: `audio-video-veo` (naming convention `audio-video-<model>`) uses the same gateway
  profile and both skills; its prompt is `prompts/audio-video-veo.md`.
- **Reference images**: the API accepts up to 3 `referenceImages` (`referenceType: "asset"`) on Veo 3.1
  models, with `duration_s=8`; they cannot be combined with a first-frame `input_image`. This is taken
  from Google's published docs and was not exercised against the live API (no key yet): the request
  shape is built in `providers/veo.py` and is the first thing to re-check with a real key.
