"""MCP tool table: schemas (``TOOLS``) and handlers (``HANDLERS``: args dict -> JSON text)."""
from __future__ import annotations

import json
import os
import shutil
from collections.abc import Callable

from .. import ffmpeg, jobs, ops, paths, settings, veo_jobs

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
        "running_jobs": jobs.running_jobs(),
    })


def av_probe(args: dict) -> str:
    real = paths.resolve_input(args.get("path"), "path")
    doc = ffmpeg.probe(real)
    return _dump({"path": real, "summary": ffmpeg.summarize(doc), "ffprobe": doc})


def _job_tool(name: str):
    """Wrap an op builder as a handler: resolve the output, start a detached job, wait wait_s."""
    builder = getattr(ops, name.removeprefix("av_"))

    def handler(args: dict) -> str:
        wait_s = jobs.clamp_wait(args.get("wait_s"))
        lim = limits()
        overwrite = bool(args.get("overwrite", False))
        if name == "av_frames_extract":
            final = paths.resolve_output_dir(args.get("output_dir"), "output_dir")
        else:
            final = paths.resolve_output(args.get("output"), overwrite)
        job_id = jobs.new_job_id()
        jdir = jobs.jobs_root() / job_id
        try:
            jdir.mkdir(parents=True)
            # ffmpeg writes here; the runner renames (or moves the staged frames) on success
            partial = (os.path.join(final, f".{job_id}.partial") if name == "av_frames_extract"
                       else jobs.partial_path(final, job_id))
            plan = builder(args, partial, lim, str(jdir)) if name == "av_concat" else builder(args, partial, lim)
            jobs.start(name, job_id, final, partial, overwrite, plan, lim)
        except (ops.ArgError, jobs.JobError) as exc:
            shutil.rmtree(jdir, ignore_errors=True)
            raise ToolError(str(exc)) from exc
        except Exception:
            shutil.rmtree(jdir, ignore_errors=True)
            raise
        return _dump(jobs.wait(job_id, wait_s))

    return handler


def av_job_status(args: dict) -> str:
    try:
        return _dump(jobs.wait(args.get("job_id"), jobs.clamp_wait(args.get("wait_s") or 0)))
    except jobs.JobError as exc:
        raise ToolError(str(exc)) from exc


def av_job_cancel(args: dict) -> str:
    try:
        return _dump(jobs.cancel(args.get("job_id")))
    except jobs.JobError as exc:
        raise ToolError(str(exc)) from exc


def av_job_list(args: dict) -> str:
    limit = args.get("limit", 20)
    return _dump({"jobs": jobs.listing(limit if isinstance(limit, int) and not isinstance(limit, bool) else 20)})


def av_veo_generate(args: dict) -> str:
    return _dump(veo_jobs.generate(args, limits()))


def av_veo_status(args: dict) -> str:
    try:
        wait_s = jobs.clamp_wait(args.get("wait_s") or 0)
    except jobs.JobError as exc:
        raise ToolError(str(exc)) from exc
    return _dump(veo_jobs.status(args.get("job_id"), wait_s, limits()))


def av_veo_download(args: dict) -> str:
    return _dump(veo_jobs.download(args.get("job_id"), args.get("output"), bool(args.get("overwrite", False)),
                                   limits()))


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


def _schema(desc: str, props: dict, required: list[str], out_key: str = "output") -> dict:
    props = dict(props)
    props.setdefault(out_key, {"type": "string", "description": "Absolute path of the file (or folder) to write."})
    props.setdefault("overwrite", {"type": "boolean", "description": "Replace an existing output (default false)."})
    props.setdefault("wait_s", {"type": "number", "description": "Seconds to wait for the result "
                     "(default 45, max 240). If the job is still running you get status=running "
                     "and a job_id; poll av_job_status."})
    required = [*required, out_key]
    return {"description": desc + " " + _PATH_NOTE,
            "inputSchema": {"type": "object", "properties": props, "required": required}}


_S, _N, _B = {"type": "string"}, {"type": "number"}, {"type": "boolean"}


def _t(desc: str, **kw) -> dict:
    return {"type": kw.pop("type", "number"), "description": desc, **kw}


_JOB_TOOLS = {
    "av_transcode": _schema(
        "Re-encode a file (codec, quality, fps). Defaults follow the output extension "
        "(.mp4 h264+aac, .webm vp9+opus, .mp3, ...).",
        {"input": _t("Input media path.", type="string"),
         "video_codec": {"enum": ["h264", "vp9", "copy", "none"]},
         "audio_codec": {"enum": ["aac", "mp3", "opus", "flac", "pcm", "copy", "none"]},
         "crf": _N, "preset": {"enum": ["ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow"]},
         "fps": _N, "audio_bitrate_k": _N, "pix_fmt": {"enum": ["yuv420p", "yuv422p", "yuv444p"]},
         "faststart": _B}, ["input"]),
    "av_extract_audio": _schema(
        "Extract the audio track to an audio file (.mp3 .m4a .wav .flac .ogg .opus), optionally a time range.",
        {"input": _t("Input media path.", type="string"),
         "codec": {"enum": ["aac", "mp3", "opus", "flac", "pcm", "copy"]}, "sample_rate": _N,
         "channels": _N, "start": _t("Start, seconds."), "duration": _t("Length, seconds."),
         "stream_index": _N}, ["input"]),
    "av_mux": _schema(
        "Put an audio file under a video. The video stream is copied untouched. mode=replace drops the "
        "video's own audio, add keeps it as a first track and appends the new one, mix blends both "
        "(needs a video that has audio). Works on silent videos (replace/add).",
        {"video": _t("Video path.", type="string"), "audio": _t("Audio (or media with audio) path.", type="string"),
         "mode": {"enum": ["replace", "add", "mix"]}, "fit": {"enum": ["shortest", "video"],
         "description": "shortest: stop at the shorter input. video: trim or pad the audio to the video length."},
         "loop_audio": _B, "audio_offset_s": _t("Delay the audio by this many seconds (negative skips into it)."),
         "audio_volume": _t("Gain, 1.0 = unchanged.")}, ["video", "audio"]),
    "av_trim": _schema(
        "Cut a time range. precise=true re-encodes (frame accurate); false copies streams (fast, snaps to keyframes).",
        {"input": _t("Input media path.", type="string"), "start": _t("Start, seconds."),
         "end": _t("End, seconds (or pass duration)."), "duration": _t("Length, seconds."),
         "precise": _B}, ["input"]),
    "av_concat": _schema(
        "Join 2 to 50 clips in order. mode=auto stream-copies when all clips share codec, size and fps, "
        "otherwise re-encodes to the first clip's size, fps and sample rate.",
        {"inputs": {"type": "array", "items": _S, "minItems": 2, "maxItems": 50,
                    "description": "Input paths, in order."},
         "mode": {"enum": ["auto", "copy", "reencode"]}}, ["inputs"]),
    "av_scale_crop": _schema(
        "Resize, crop and pad a video or image. crop is applied first, then scaling by fit "
        "(cover fills and crops, contain letterboxes with pad_color, stretch ignores the ratio). "
        "Output sizes are rounded down to even numbers.",
        {"input": _t("Input media path.", type="string"), "width": _N, "height": _N,
         "fit": {"enum": ["cover", "contain", "stretch", "none"]},
         "gravity": {"enum": ["center", "top", "bottom", "left", "right"]},
         "pad_color": _t("#RRGGBB or a basic colour name.", type="string"),
         "crop": {"type": "object", "properties": {"x": _N, "y": _N, "w": _N, "h": _N}}}, ["input"]),
    "av_overlay": _schema(
        "Composite a foreground (image or video) over a background video. mode=alpha uses the "
        "foreground's own transparency, colorkey/chromakey remove key_color from it (green screen), "
        "blend merges the whole frame with blend_mode.",
        {"background": _t("Background video path.", type="string"),
         "foreground": _t("Foreground image or video path.", type="string"),
         "mode": {"enum": ["alpha", "colorkey", "chromakey", "blend"]},
         "key_color": _t("#RRGGBB, default 0x00ff00.", type="string"), "similarity": _N, "softness": _N,
         "blend_mode": {"enum": ["normal", "screen", "multiply", "overlay", "add"]}, "opacity": _N,
         "x": {"description": "Pixels or 'center'."}, "y": {"description": "Pixels or 'center'."},
         "fg_width": _N, "fg_height": _N, "fg_fit": {"enum": ["none", "cover", "contain"]},
         "start": _t("When the foreground appears, seconds."), "end": _t("When it disappears, seconds."),
         "duration_from": {"enum": ["background", "foreground", "shortest"]},
         "audio": {"enum": ["background", "foreground", "mix", "none"]}}, ["background", "foreground"]),
}
_JOB_TOOLS.update({
    "av_frames_extract": _schema(
        "Dump frames to image files frame_000001.png ... in output_dir (a staging copy is moved in on "
        "success). Pass fps or every_nth, optionally a start and duration. Capped by max_frames.",
        {"input": _t("Input video path.", type="string"), "fps": _N, "every_nth": _N, "start": _N,
         "duration": _N, "format": {"enum": ["png", "jpg"]}, "max_frames": _N},
        ["input"], out_key="output_dir"),
    "av_frames_to_video": _schema(
        "Build a video from numbered images (pattern like frame_%06d.png) at a frame rate, with an "
        "optional audio file. keep_alpha=true keeps transparency and needs a .webm or .mov output.",
        {"input_dir": _t("Folder with the images.", type="string"), "fps": _N,
         "pattern": _t("File name pattern, default frame_%06d.png.", type="string"),
         "audio": _t("Optional audio path.", type="string"), "crf": _N, "keep_alpha": _B},
        ["input_dir", "fps"]),
    "av_background_replace": _schema(
        "Replace the background of a clip without ML. method=matte takes a grayscale matte (image or "
        "video, white = keep); method=difference subtracts an image of the empty background "
        "(clean_frame): it leaves holes and halos on moving or noisy backgrounds. background is an "
        "image, a video or color:#RRGGBB.",
        {"foreground": _t("Clip whose background is replaced.", type="string"),
         "background": _t("Image/video path or color:#RRGGBB.", type="string"),
         "method": {"enum": ["matte", "difference"]}, "matte": _t("Grayscale matte path.", type="string"),
         "clean_frame": _t("Empty-background image path.", type="string"), "threshold": _N, "softness": _N,
         "bg_fit": {"enum": ["cover", "contain", "stretch"]},
         "audio": {"enum": ["foreground", "background", "none"]}}, ["foreground", "background"]),
})
for _name, _spec in _JOB_TOOLS.items():
    TOOLS.append({"name": _name, **_spec})

TOOLS += [
    {"name": "av_job_status",
     "description": "State of a job: running (with progress), succeeded (with output and probe), failed "
                    "(with the last stderr lines), cancelled or interrupted (core was restarted mid-job).",
     "inputSchema": {"type": "object", "properties": {"job_id": _S, "wait_s": _t("Block up to this many seconds (max 240).")},
                     "required": ["job_id"]}},
    {"name": "av_job_cancel",
     "description": "Stop a running job and remove its partial file.",
     "inputSchema": {"type": "object", "properties": {"job_id": _S}, "required": ["job_id"]}},
    {"name": "av_job_list",
     "description": "Most recent jobs (newest first) with their status.",
     "inputSchema": {"type": "object", "properties": {"limit": _N}}},
]

_VEO_NOTE = (" Remote generation through the Gemini API (billed per use on the API key, separate from "
             "Google subscription credits). If no key is configured the call returns "
             "credential_not_configured.")
TOOLS += [
    {"name": "av_veo_generate",
     "description": "Start a Veo video generation and return a job_id (takes minutes; poll av_veo_status). "
                    "Text-to-video, or image-to-video with input_image, or subject guidance with up to 3 "
                    "reference_images (those need duration_s=8 and cannot be combined with input_image)."
                    + _VEO_NOTE + " " + _PATH_NOTE,
     "inputSchema": {"type": "object", "properties": {
         "prompt": {"type": "string", "description": "What to generate (max 4000 characters)."},
         "input_image": {"type": "string", "description": "Absolute path of a first-frame image (.png .jpg .webp)."},
         "reference_images": {"type": "array", "items": _S, "maxItems": 3,
                              "description": "Up to 3 absolute image paths of one subject to keep consistent."},
         "aspect_ratio": {"enum": ["16:9", "9:16"], "description": "Default 16:9."},
         "duration_s": {"enum": [4, 6, 8], "description": "Default 8."},
         "resolution": {"enum": ["720p", "1080p"], "description": "Default 720p; 1080p needs duration_s=8."},
         "negative_prompt": _S,
         "model": {"type": "string", "description": "A veo-* model id; default from the app config veo_model."}},
         "required": ["prompt"]}},
    {"name": "av_veo_status",
     "description": "State of a Veo generation job: running, succeeded (then av_veo_download) or failed "
                    "(with the reason, for example a safety filter)." + _VEO_NOTE,
     "inputSchema": {"type": "object", "properties": {"job_id": _S, "wait_s": _t("Poll for up to this many seconds (max 240).")},
                     "required": ["job_id"]}},
    {"name": "av_veo_download",
     "description": "Save a succeeded Veo video to an .mp4 path. Generated videos are only kept by the API "
                    "for about two days. " + _PATH_NOTE,
     "inputSchema": {"type": "object", "properties": {
         "job_id": _S, "output": {"type": "string", "description": "Absolute .mp4 path to write."},
         "overwrite": _B}, "required": ["job_id", "output"]}},
]

HANDLERS: dict[str, Callable[[dict], str]] = {
    "av_info": av_info, "av_probe": av_probe, "av_job_status": av_job_status,
    "av_job_cancel": av_job_cancel, "av_job_list": av_job_list,
    "av_veo_generate": av_veo_generate, "av_veo_status": av_veo_status, "av_veo_download": av_veo_download,
    **{name: _job_tool(name) for name in _JOB_TOOLS},
}
