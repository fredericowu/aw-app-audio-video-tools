---
name: aw-audio-video-tools
description: Probe, convert, cut, join, mux audio, resize/crop, key and composite video, dump or assemble frames, and replace a clip's background with the av_* MCP tools (bundled static ffmpeg, paths confined to .tmp/ and mapped folders, long jobs as pollable job ids). Read before calling any av_ tool.
---

# aw-audio-video-tools

Media tools for agents, backed by a pinned static ffmpeg 7.0.2 that the app installs itself
(`aw-ffmpeg`, `aw-ffprobe`, under `$AW_WORKSPACE_HOME/data/audio-video-tools/`). Nothing is
installed on the host. Through the gateway the tools are named `aw__audio_video_tools__av_*`
(for example `aw__audio_video_tools__av_probe`).

## Where files may live

- Read: the workspace `.tmp/` (`/opt/aw-workspace/.tmp`) and every mapped folder.
- Write: `.tmp/` and mapped folders mapped read-write.
- Paths must be absolute. `/tmp`, `..`, symlinks that leave the roots, URLs and anything else are
  refused. Error codes: `path_not_allowed`, `path_read_only`, `output_exists`, `input_not_found`,
  `format_not_allowed`, `busy`, `disk_low`, `job_not_found`.
- An existing output is refused unless `overwrite=true`. Output extensions: mp4 mov mkv webm m4a
  mp3 wav flac ogg opus gif png jpg.
- Inputs must be plain media files (mp4, mov, mkv, webm, avi, mp3, wav, flac, ogg, aac, gif, still
  images). Playlists and script containers (HLS, concat lists, ...) are refused on purpose.
- Colours are `#RRGGBB`, `0xRRGGBB` or a basic name. No free text ever reaches ffmpeg filters.

## Jobs and `wait_s`

Every tool except `av_info` and `av_probe` runs as a detached job on disk, so it survives a core
worker change. Pass `wait_s` (default 45, max 240):

- finished inside `wait_s`: you get `{status: "succeeded", job_id, output, size_bytes, elapsed_s, probe}`.
- still running: `{status: "running", job_id, progress: {out_time_s, percent, speed}}`. Call
  `av_job_status(job_id, wait_s=...)` until it says `succeeded`, `failed` (with the last stderr
  lines), `cancelled` or `interrupted` (core was restarted mid-job; nothing is resumed).
- `wait_s=0` returns at once with a `job_id`; use it for long work and poll.
- Limits (config): 2 concurrent jobs (a third gets `busy`), 1800 s per job, 2 threads, nice 10,
  1 GiB free-disk floor, 2000 frames for `av_frames_extract`. Job files are pruned after 24 h.
- Output is written as `.<name>.<jobid>.partial.<ext>` and renamed on success, so a failed or
  cancelled job leaves nothing at the requested name.

## Tools

| Tool | What it does |
|---|---|
| `av_info` | ffmpeg version, read/write roots, limits, running jobs |
| `av_probe(path)` | ffprobe format and streams JSON plus a one-line summary (synchronous) |
| `av_transcode(input, output, video_codec, audio_codec, crf, preset, fps, audio_bitrate_k, pix_fmt, faststart)` | re-encode; codecs default by output extension |
| `av_extract_audio(input, output, codec, sample_rate, channels, start, duration, stream_index)` | audio track to mp3/m4a/wav/flac/ogg/opus |
| `av_mux(video, audio, output, mode, fit, loop_audio, audio_offset_s, audio_volume)` | put audio under a video, video stream copied. `replace` (default), `add` (keeps the original track first), `mix` (needs a video with audio). Works on silent videos. `fit=video` trims or pads the audio to the video length |
| `av_trim(input, output, start, end or duration, precise)` | cut a range; `precise=false` is a fast keyframe copy |
| `av_concat(inputs[2..50], output, mode)` | join clips; `auto` copies when all share codec/size/fps, else re-encodes to the first clip's size, fps and sample rate (clips without audio get silence) |
| `av_scale_crop(input, output, width, height, fit, gravity, pad_color, crop{x,y,w,h})` | crop first, then scale: `cover` fills and crops, `contain` letterboxes, `stretch`, `none`. Even sizes. Image outputs (png/jpg) give one frame |
| `av_overlay(background, foreground, output, mode, key_color, similarity, softness, blend_mode, opacity, x, y, fg_width, fg_height, fg_fit, start, end, duration_from, audio)` | `alpha` uses the foreground's transparency, `colorkey`/`chromakey` remove `key_color` (green screen), `blend` merges whole frames. `x`/`y` take pixels or `"center"` |
| `av_frames_extract(input, output_dir, fps or every_nth, start, duration, format, max_frames)` | `frame_000001.png ...`; returns count, first, last |
| `av_frames_to_video(input_dir, fps, output, pattern, audio, crf, keep_alpha)` | images to video; `keep_alpha` needs `.webm` or `.mov` |
| `av_background_replace(foreground, background, output, method, matte, clean_frame, threshold, softness, bg_fit, audio)` | `background` is an image, a video or `color:#RRGGBB` |
| `av_job_status(job_id, wait_s)`, `av_job_cancel(job_id)`, `av_job_list(limit)` | follow, stop (partial file removed) and list jobs |

## Recipes

- Add music to a silent clip: `av_mux(video, audio, output, fit="video", loop_audio=true)`.
- Green-screen over a scene: `av_overlay(background=scene, foreground=keyed_clip, mode="chromakey",
  key_color="#00ff00", similarity=0.3, x="center", y="center")`. Lower `similarity` if the subject
  eats into the key, raise `softness` for softer edges.
- Key a Veo/Flow green-screen clip (dark clothing goes translucent under `chromakey`): use a
  green-dominance key instead. With `d = g - max(r, b)`: `alpha = 1 - clip((d - 18) / (70 - 18), 0, 1)`,
  blur alpha with sigma 0.8, despill `g = min(g, max(r, b) + 6)`, then composite over the new
  background (numpy/cv2 over `av_frames_extract` output, then `av_frames_to_video`). Full recipe and
  the Flow UI steps: `skills/aw-google-flow/SKILL.md`.
- Cut then resize for a vertical short: `av_trim` then `av_scale_crop(width=1080, height=1920, fit="cover")`.
- Frame-by-frame editing: `av_frames_extract` -> edit the images elsewhere -> `av_frames_to_video`.
- Always `av_probe` the result when the next step depends on its duration or streams.

## Background replacement: what it can and cannot do

There is no ML here. `av_background_replace` has two non-ML methods:

- `method="matte"`: you supply a grayscale matte (image, or a video of the same length) where
  white keeps the foreground and black becomes the new background. Quality is whatever the matte is.
- `method="difference"`: you supply `clean_frame`, a still of the empty background, and each
  pixel that differs from it by more than `threshold` (0..1, default 0.12) is kept; `softness`
  blurs the edge. This is arithmetic on pixels. On an AI-generated or handheld clip with a moving,
  noisy or lit-differently background it leaves holes in the subject and halos around it. Use it
  for a locked-off camera with a static background; otherwise key with `av_overlay` or build a matte.

## Veo generation (Gemini API)

- `av_veo_generate(prompt, input_image?, reference_images?, aspect_ratio?, duration_s?, resolution?, negative_prompt?, model?)`
  returns a `job_id` after the API accepts it; `av_veo_status(job_id, wait_s?)` polls (wait up to 240 s,
  generation takes minutes); `av_veo_download(job_id, output)` saves the `.mp4` (the API keeps it about
  two days). Then `av_probe` it and finish with the ffmpeg tools. These ids are separate from `av_job_*`.
- Rules the app enforces: `duration_s` 4/6/8 (default 8); `reference_images` (max 3) and
  `resolution="1080p"` need `duration_s=8`; `input_image` and `reference_images` are exclusive.
- **API vs Flow UI**: the API is pay-per-use on the key (cost per generated second), separate from the
  Google subscription credits the Flow UI spends. It has no Flow scene builder or project history; the
  prompt rules in `aw-google-flow` still apply.
- **Reference images / subject consistency**: Google documents up to 3 asset reference images on
  Veo 3.1 models (8 s only), which is the API route to keep a subject consistent. Not yet exercised live
  here; if the API answers "not supported" for a model, report it and use `input_image` or the Flow UI.
- **No key configured**: every call returns `credential_not_configured`. Stop and tell the user; never
  ask for or look for a key. Never print one.

## Failure modes seen

- Static ffmpeg can crash (exit -11) on MPEG-TS input; the app reports it as a failed read. Convert
  such a file elsewhere first.
- If a tool is missing from `tools/list` right after an app update, the gateway re-checks upstreams
  every 60 s; run `aw-workspace-cli doctor`.

## Agents

The app seeds three agents that use these tools through the `audio-video-tools` gateway profile: `audio-video` (default, ffmpeg-only), `audio-video-matting` (matting recommendation: RVM or MODNet on the original video; other models are the user's choice) and `audio-video-veo`. Model-specific agents are named `audio-video-<model>`; `audio-video-veo` generates video through the Gemini API (see "Veo generation"); the Flow UI route is in the `aw-google-flow` skill.

