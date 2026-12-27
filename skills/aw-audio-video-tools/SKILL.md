---
name: aw-audio-video-tools
description: Probe, convert, cut, mux, key and composite audio/video with the av_* MCP tools (bundled static ffmpeg, paths confined to .tmp/ and mapped folders, long jobs as pollable job ids). Read before calling any av_ tool.
---

# aw-audio-video-tools

Media tools for agents, backed by a pinned static ffmpeg 7.0.2 that the app installs itself
(`aw-ffmpeg`, `aw-ffprobe`). Nothing is installed on the host.

## Where files may live

- Read: the workspace `.tmp/` (`/opt/aw-workspace/.tmp`) and any mapped folder.
- Write: `.tmp/` and mapped folders mapped read-write.
- Paths must be absolute. `/tmp`, `..`, symlinks that leave the roots and anything else are
  refused with `path_not_allowed`. Error codes: `path_not_allowed`, `path_read_only`,
  `output_exists`, `input_not_found`, `format_not_allowed`.

## Tools available now

- `av_info`: ffmpeg version, the read and write roots, limits.
- `av_probe(path)`: ffprobe format and streams JSON plus a one-line summary.

More tools (transcode, mux, trim, concat, scale/crop, overlay, frames, background replace and the
job tools) arrive in the next releases of this app; this file is updated with each one.

The gateway names these `aw__audio_video_tools__av_*` (check the live `tools/list`).
