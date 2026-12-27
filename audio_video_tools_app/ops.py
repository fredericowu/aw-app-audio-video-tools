"""One argv builder per job tool. Pure functions: validated args in, ffmpeg arguments out.

No caller text reaches a filtergraph: numbers are parsed and clamped, modes are enums, colours
match a strict pattern, and all media enters through ``-i`` (never ``movie=``).
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

from . import ffmpeg, paths
from .jobs import Plan

VIDEO_EXTS = (".mp4", ".mov", ".mkv", ".webm")
AUDIO_EXTS = (".m4a", ".mp3", ".wav", ".flac", ".ogg", ".opus")
IMAGE_EXTS = (".png", ".jpg")
COLOR_RE = re.compile(r"^(0x|#)[0-9A-Fa-f]{6}$")
NAMED_COLORS = ("black", "white", "red", "green", "blue", "yellow", "cyan", "magenta", "gray")
PRESETS = ("ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow")
V_CODECS = {"h264": ["-c:v", "libx264"], "vp9": ["-c:v", "libvpx-vp9"]}
A_CODECS = {"aac": ["-c:a", "aac"], "mp3": ["-c:a", "libmp3lame"], "opus": ["-c:a", "libopus"],
            "flac": ["-c:a", "flac"], "pcm": ["-c:a", "pcm_s16le"]}
DEFAULT_AUDIO = {".mp4": "aac", ".mov": "aac", ".mkv": "aac", ".webm": "opus", ".m4a": "aac",
                 ".mp3": "mp3", ".wav": "pcm", ".flac": "flac", ".ogg": "opus", ".opus": "opus"}
BLEND_MODES = {"normal": "normal", "screen": "screen", "multiply": "multiply", "overlay": "overlay",
               "add": "addition"}


class ArgError(Exception):
    """A caller mistake in a tool argument (surfaces as a readable tool error)."""


@dataclass
class Media:
    path: str
    doc: dict

    @property
    def video(self) -> dict | None:
        return next((s for s in self.doc.get("streams", []) if s.get("codec_type") == "video"), None)

    @property
    def has_audio(self) -> bool:
        return any(s.get("codec_type") == "audio" for s in self.doc.get("streams", []))

    @property
    def duration(self) -> float | None:
        try:
            return float((self.doc.get("format") or {}).get("duration"))
        except (TypeError, ValueError):
            return None

    @property
    def is_image(self) -> bool:
        fmt = (self.doc.get("format") or {}).get("format_name", "")
        return bool(self.video) and (fmt.endswith("_pipe") or fmt == "image2")

    @property
    def size(self) -> tuple[int, int]:
        v = self.video or {}
        return int(v.get("width") or 0), int(v.get("height") or 0)

    @property
    def fps(self) -> float:
        for key in ("avg_frame_rate", "r_frame_rate"):
            try:
                num, _, den = str((self.video or {}).get(key, "")).partition("/")
                val = float(num) / float(den or 1)
                if val > 0:
                    return max(1.0, min(120.0, round(val, 3)))
            except (ValueError, ZeroDivisionError):
                continue
        return 25.0

    @property
    def sample_rate(self) -> int:
        for s in self.doc.get("streams", []):
            if s.get("codec_type") == "audio":
                try:
                    return int(s.get("sample_rate"))
                except (TypeError, ValueError):
                    break
        return 44100


def open_media(value, what: str) -> Media:
    real = paths.resolve_input(value, what)
    return Media(real, ffmpeg.probe(real))


# ---- argument parsing ---------------------------------------------------------------------

def num(args: dict, key: str, default, lo: float, hi: float, as_int: bool = False):
    value = args.get(key)
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ArgError(f"{key} must be a number")
    value = max(lo, min(hi, value))
    return int(value) if as_int else float(value)


def enum(args: dict, key: str, allowed, default):
    value = args.get(key, default)
    if value is None:
        return default
    if value not in allowed:
        raise ArgError(f"{key} must be one of {', '.join(map(str, allowed))}")
    return value


def color(args: dict, key: str, default: str) -> str:
    value = args.get(key, default)
    if isinstance(value, str) and value in NAMED_COLORS:
        return value
    if isinstance(value, str) and COLOR_RE.match(value):
        return "0x" + value[-6:]
    raise ArgError(f"{key} must be #RRGGBB, 0xRRGGBB or one of {', '.join(NAMED_COLORS)}")


def even(n: int) -> int:
    return max(2, n - (n % 2))


# ---- shared argv pieces -------------------------------------------------------------------

def inp(path: str, *pre: str) -> list[str]:
    """One input, with the protocol and format whitelists applied to it."""
    return [*pre, "-protocol_whitelist", ffmpeg.PROTOCOL_WHITELIST, "-format_whitelist",
            ffmpeg.FORMAT_WHITELIST, "-i", paths.as_input_arg(path)]


def out_args(out: str, threads: int) -> list[str]:
    return ["-threads", str(threads), "-y", paths.as_input_arg(out)]


def video_codec_args(ext: str, crf=None, preset="medium", pix_fmt="yuv420p") -> list[str]:
    if ext == ".webm":
        return [*V_CODECS["vp9"], "-crf", str(32 if crf is None else crf), "-b:v", "0",
                "-row-mt", "1", "-pix_fmt", pix_fmt]
    return [*V_CODECS["h264"], "-crf", str(23 if crf is None else crf), "-preset", preset,
            "-pix_fmt", pix_fmt]


def audio_codec_args(codec: str, bitrate_k: int | None = None) -> list[str]:
    args = list(A_CODECS[codec])
    if bitrate_k and codec in ("aac", "mp3", "opus"):
        args += ["-b:a", f"{bitrate_k}k"]
    return args


def require_ext(out: str, allowed: tuple, what: str = "output") -> str:
    ext = os.path.splitext(out)[1].lower()
    if ext not in allowed:
        raise paths.PathError("format_not_allowed", f"{what} extension {ext!r} must be one of "
                              f"{', '.join(allowed)} for this tool")
    return ext


def encode_args(ext: str, media: Media, limits: dict) -> list[str]:
    """Default re-encode settings for an output extension, given what the source contains."""
    args: list[str] = []
    if ext in VIDEO_EXTS and media.video:
        args += video_codec_args(ext)
    elif ext == ".gif":
        pass
    if ext in DEFAULT_AUDIO and media.has_audio:
        args += audio_codec_args(DEFAULT_AUDIO[ext])
    return args


def even_scale() -> str:
    return "scale=trunc(iw/2)*2:trunc(ih/2)*2"


# ---- transcode ----------------------------------------------------------------------------

def transcode(args: dict, out: str, limits: dict) -> Plan:
    media = open_media(args.get("input"), "input")
    ext = os.path.splitext(out)[1].lower()
    vcodec = enum(args, "video_codec", ("h264", "vp9", "copy", "none"), None)
    acodec = enum(args, "audio_codec", ("aac", "mp3", "opus", "flac", "pcm", "copy", "none"), None)
    if vcodec is None:
        vcodec = "none" if ext in AUDIO_EXTS else ("vp9" if ext == ".webm" else "h264")
    if acodec is None:
        acodec = DEFAULT_AUDIO.get(ext, "none")
    crf = num(args, "crf", None, 0, 63, as_int=True)
    preset = enum(args, "preset", PRESETS, "medium")
    pix_fmt = enum(args, "pix_fmt", ("yuv420p", "yuv422p", "yuv444p"), "yuv420p")
    fps = num(args, "fps", None, 1, 120)
    abr = num(args, "audio_bitrate_k", None, 16, 512, as_int=True)
    argv = inp(media.path)
    if vcodec != "none" and media.video:
        argv += ["-map", "0:v:0"]
        if vcodec == "copy":
            argv += ["-c:v", "copy"]
            if fps:
                raise ArgError("fps cannot be combined with video_codec=copy")
        else:
            filters = [even_scale()] + ([f"fps={fps:g}"] if fps else [])
            argv += ["-vf", ",".join(filters)]
            argv += video_codec_args(".webm" if vcodec == "vp9" else ".mp4", crf, preset, pix_fmt)
    if acodec != "none" and media.has_audio:
        argv += ["-map", "0:a:0", *(["-c:a", "copy"] if acodec == "copy" else audio_codec_args(acodec, abr))]
    if args.get("faststart", True) and ext in (".mp4", ".mov") and vcodec != "none":
        argv += ["-movflags", "+faststart"]
    if "-map" not in argv:
        raise ArgError("nothing to write: the chosen codecs leave no stream from the input")
    return Plan([argv + out_args(out, limits["threads"])], media.duration)


# ---- extract_audio ------------------------------------------------------------------------

def extract_audio(args: dict, out: str, limits: dict) -> Plan:
    media = open_media(args.get("input"), "input")
    ext = require_ext(out, AUDIO_EXTS)
    if not media.has_audio:
        raise ArgError("the input has no audio stream")
    idx = num(args, "stream_index", 0, 0, 31, as_int=True)
    codec = enum(args, "codec", (*A_CODECS, "copy"), DEFAULT_AUDIO[ext])
    start = num(args, "start", None, 0, 1e6)
    dur = num(args, "duration", None, 0.01, 1e6)
    pre = (["-ss", f"{start:g}"] if start else [])
    argv = inp(media.path, *pre) + (["-t", f"{dur:g}"] if dur else [])
    argv += ["-vn", "-map", f"0:a:{idx}"]
    argv += ["-c:a", "copy"] if codec == "copy" else audio_codec_args(codec)
    if args.get("sample_rate") is not None:
        argv += ["-ar", str(num(args, "sample_rate", 44100, 8000, 192000, as_int=True))]
    if args.get("channels") is not None:
        argv += ["-ac", str(num(args, "channels", 2, 1, 8, as_int=True))]
    return Plan([argv + out_args(out, limits["threads"])], dur or media.duration)


# ---- mux ----------------------------------------------------------------------------------

def mux(args: dict, out: str, limits: dict) -> Plan:
    video = open_media(args.get("video"), "video")
    audio = open_media(args.get("audio"), "audio")
    ext = require_ext(out, VIDEO_EXTS)
    if not video.video:
        raise ArgError("video has no video stream")
    if not audio.has_audio:
        raise ArgError("audio has no audio stream")
    mode = enum(args, "mode", ("replace", "add", "mix"), "replace")
    fit = enum(args, "fit", ("shortest", "video"), "shortest")
    loop = bool(args.get("loop_audio", False))
    offset = num(args, "audio_offset_s", 0.0, -3600, 3600)
    volume = num(args, "audio_volume", 1.0, 0.0, 10.0)
    vdur = video.duration
    if vdur is None:
        raise ArgError("could not read the video duration")
    if mode == "mix" and not video.has_audio:
        raise ArgError("mode=mix needs a video with its own audio; this one is silent "
                       "(use mode=replace or add)")
    chain = []
    if offset > 0:
        chain.append(f"adelay={int(offset * 1000)}:all=1")
    elif offset < 0:
        chain += [f"atrim=start={-offset:g}", "asetpts=PTS-STARTPTS"]
    if volume != 1.0:
        chain.append(f"volume={volume:g}")
    if fit == "video":
        chain.append("apad")
    graph = f"[1:a:0]{','.join(chain) if chain else 'anull'}[na]"
    if mode == "mix":
        graph += ";[0:a:0][na]amix=inputs=2:duration=longest:normalize=0[a]"
        maps = ["-map", "0:v:0", "-map", "[a]"]
    elif mode == "add":
        maps = ["-map", "0:v:0"] + (["-map", "0:a:0"] if video.has_audio else []) + ["-map", "[na]"]
    else:
        maps = ["-map", "0:v:0", "-map", "[na]"]
    argv = inp(video.path) + inp(audio.path, *(["-stream_loop", "-1"] if loop else []))
    argv += ["-filter_complex", graph, *maps, "-c:v", "copy",
             *audio_codec_args("opus" if ext == ".webm" else "aac")]
    argv += ["-t", f"{vdur:.3f}"] if (fit == "video" or loop) else ["-shortest"]
    if ext in (".mp4", ".mov"):
        argv += ["-movflags", "+faststart"]
    return Plan([argv + out_args(out, limits["threads"])], vdur)


# ---- trim ---------------------------------------------------------------------------------

def trim(args: dict, out: str, limits: dict) -> Plan:
    media = open_media(args.get("input"), "input")
    ext = os.path.splitext(out)[1].lower()
    start = num(args, "start", 0.0, 0, 1e6)
    end = num(args, "end", None, 0, 1e6)
    dur = num(args, "duration", None, 0.01, 1e6)
    if end is not None and dur is not None:
        raise ArgError("pass end or duration, not both")
    if end is not None:
        if end <= start:
            raise ArgError("end must be greater than start")
        dur = end - start
    precise = bool(args.get("precise", True))
    argv = inp(media.path, *(["-ss", f"{start:g}"] if start else []))
    if dur:
        argv += ["-t", f"{dur:g}"]
    if precise:
        argv += encode_args(ext, media, limits)
        if media.video and ext in VIDEO_EXTS:
            argv += ["-vf", even_scale()]
    else:
        argv += ["-c", "copy", "-avoid_negative_ts", "make_zero"]
    if ext in (".mp4", ".mov"):
        argv += ["-movflags", "+faststart"]
    total = dur or ((media.duration or 0) - start)
    return Plan([argv + out_args(out, limits["threads"])], total if total > 0 else None)


# ---- concat -------------------------------------------------------------------------------

def _signature(m: Media) -> tuple:
    v = m.video or {}
    return (v.get("codec_name"), v.get("width"), v.get("height"), v.get("pix_fmt"), m.fps,
            m.has_audio, m.sample_rate if m.has_audio else None)


def concat(args: dict, out: str, limits: dict, job_dir: str) -> Plan:
    raw = args.get("inputs")
    if not isinstance(raw, list) or not 2 <= len(raw) <= 50:
        raise ArgError("inputs must be a list of 2 to 50 paths")
    clips = [open_media(p, f"inputs[{i}]") for i, p in enumerate(raw)]
    ext = os.path.splitext(out)[1].lower()
    mode = enum(args, "mode", ("auto", "copy", "reencode"), "auto")
    same = len({_signature(c) for c in clips}) == 1
    if mode == "copy" and not same:
        raise ArgError("mode=copy needs clips with identical codec, size, fps and audio layout; "
                       "use mode=reencode or auto")
    total = sum(c.duration or 0 for c in clips)
    if mode == "copy" or (mode == "auto" and same):
        lst = os.path.join(job_dir, "concat.txt")
        with open(lst, "w", encoding="utf-8") as fh:
            for c in clips:
                fh.write("file '" + c.path.replace("'", "'\\''") + "'\n")
        argv = ["-protocol_whitelist", ffmpeg.PROTOCOL_WHITELIST, "-format_whitelist",
                ffmpeg.FORMAT_WHITELIST + ",concat", "-f", "concat", "-safe", "0", "-i",
                paths.as_input_arg(lst), "-c", "copy"]
        if ext in (".mp4", ".mov"):
            argv += ["-movflags", "+faststart"]
        return Plan([argv + out_args(out, limits["threads"])], total, {"concat_mode": "copy"})

    with_video = [c for c in clips if c.video]
    if with_video and len(with_video) != len(clips):
        raise ArgError("cannot mix audio-only and video clips")
    first = clips[0]
    want_audio = any(c.has_audio for c in clips)
    argv: list[str] = []
    for c in clips:
        argv += inp(c.path)
    parts = []
    sr = first.sample_rate
    if with_video:
        w, h = even(first.size[0]), even(first.size[1])
        fps = first.fps
    for i, c in enumerate(clips):
        if with_video:
            parts.append(f"[{i}:v:0]scale={w}:{h}:force_original_aspect_ratio=decrease,"
                         f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps:g},format=yuv420p[v{i}]")
        if want_audio:
            if c.has_audio:
                parts.append(f"[{i}:a:0]aresample={sr},aformat=channel_layouts=stereo[a{i}]")
            else:
                parts.append(f"anullsrc=r={sr}:cl=stereo,atrim=0:{(c.duration or 0):.3f}[a{i}]")
    seq = "".join((f"[v{i}]" if with_video else "") + (f"[a{i}]" if want_audio else "")
                  for i in range(len(clips)))
    outs = ("[v]" if with_video else "") + ("[a]" if want_audio else "")
    parts.append(f"{seq}concat=n={len(clips)}:v={1 if with_video else 0}:a={1 if want_audio else 0}{outs}")
    argv += ["-filter_complex", ";".join(parts)]
    if with_video:
        argv += ["-map", "[v]", *video_codec_args(ext)]
    if want_audio:
        argv += ["-map", "[a]", *audio_codec_args(DEFAULT_AUDIO.get(ext, "aac"))]
    if ext in (".mp4", ".mov"):
        argv += ["-movflags", "+faststart"]
    return Plan([argv + out_args(out, limits["threads"])], total, {"concat_mode": "reencode"})


# ---- scale_crop ---------------------------------------------------------------------------

_GRAVITY = {"center": ("(iw-ow)/2", "(ih-oh)/2"), "top": ("(iw-ow)/2", "0"),
            "bottom": ("(iw-ow)/2", "ih-oh"), "left": ("0", "(ih-oh)/2"),
            "right": ("iw-ow", "(ih-oh)/2")}


def scale_crop(args: dict, out: str, limits: dict) -> Plan:
    media = open_media(args.get("input"), "input")
    ext = os.path.splitext(out)[1].lower()
    if not media.video:
        raise ArgError("input has no video stream")
    width = num(args, "width", None, 2, 8192, as_int=True)
    height = num(args, "height", None, 2, 8192, as_int=True)
    fit = enum(args, "fit", ("cover", "contain", "stretch", "none"), "cover")
    gravity = enum(args, "gravity", tuple(_GRAVITY), "center")
    pad = color(args, "pad_color", "black")
    filters = []
    crop = args.get("crop")
    if crop is not None:
        if not isinstance(crop, dict):
            raise ArgError("crop must be an object {x, y, w, h}")
        cw = num(crop, "w", None, 2, 16384, as_int=True)
        ch = num(crop, "h", None, 2, 16384, as_int=True)
        if cw is None or ch is None:
            raise ArgError("crop needs w and h")
        filters.append(f"crop={cw}:{ch}:{num(crop, 'x', 0, 0, 16384, as_int=True)}:"
                       f"{num(crop, 'y', 0, 0, 16384, as_int=True)}")
    if width and height and fit != "none":
        w, h = even(width), even(height)
        if fit == "cover":
            gx, gy = _GRAVITY[gravity]
            filters += [f"scale={w}:{h}:force_original_aspect_ratio=increase", f"crop={w}:{h}:{gx}:{gy}"]
        elif fit == "contain":
            filters += [f"scale={w}:{h}:force_original_aspect_ratio=decrease",
                        f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:{pad}"]
        else:
            filters.append(f"scale={w}:{h}")
    elif (width or height) and fit != "none":
        filters.append(f"scale={even(width) if width else -2}:{even(height) if height else -2}")
    if ext not in IMAGE_EXTS + (".gif",):
        filters.append(even_scale())
    elif not filters:
        raise ArgError("nothing to do: pass width/height or crop")
    argv = inp(media.path)
    if filters:
        argv += ["-vf", ",".join(filters)]
    if ext in IMAGE_EXTS:
        argv += ["-frames:v", "1", "-an"]
    elif ext == ".gif":
        argv += ["-an"]
    else:
        argv += encode_args(ext, media, limits)
    if ext in (".mp4", ".mov"):
        argv += ["-movflags", "+faststart"]
    return Plan([argv + out_args(out, limits["threads"])], media.duration)


# ---- overlay ------------------------------------------------------------------------------

def _pos(value, axis: str) -> str:
    if value is None:
        return "0"
    if value == "center":
        return "(main_w-overlay_w)/2" if axis == "x" else "(main_h-overlay_h)/2"
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ArgError(f"{axis} must be a number or 'center'")
    return str(int(max(-16384, min(16384, value))))


def overlay(args: dict, out: str, limits: dict) -> Plan:
    bg = open_media(args.get("background"), "background")
    fg = open_media(args.get("foreground"), "foreground")
    ext = require_ext(out, VIDEO_EXTS)
    if not bg.video or not fg.video:
        raise ArgError("background and foreground both need a video or image stream")
    mode = enum(args, "mode", ("alpha", "colorkey", "chromakey", "blend"), "alpha")
    key = color(args, "key_color", "0x00ff00")
    sim = num(args, "similarity", 0.3, 0.01, 1.0)
    soft = num(args, "softness", 0.1, 0.0, 1.0)
    opacity = num(args, "opacity", 1.0, 0.0, 1.0)
    blend_mode = BLEND_MODES[enum(args, "blend_mode", tuple(BLEND_MODES), "normal")]
    fw = num(args, "fg_width", None, 2, 8192, as_int=True)
    fh = num(args, "fg_height", None, 2, 8192, as_int=True)
    fit = enum(args, "fg_fit", ("none", "cover", "contain"), "none")
    start = num(args, "start", 0.0, 0, 1e6)
    end = num(args, "end", None, 0, 1e6)
    dur_from = enum(args, "duration_from", ("background", "foreground", "shortest"), "background")
    audio = enum(args, "audio", ("background", "foreground", "mix", "none"), "background")
    x, y = _pos(args.get("x"), "x"), _pos(args.get("y"), "y")
    bw, bh = bg.size

    pre = []
    if mode == "blend":
        fw, fh, fit = bw, bh, "cover"
    if fw and fh:
        if fit == "cover":
            pre += [f"scale={fw}:{fh}:force_original_aspect_ratio=increase", f"crop={fw}:{fh}"]
        elif fit == "contain":
            pre.append(f"scale={fw}:{fh}:force_original_aspect_ratio=decrease")
        else:
            pre.append(f"scale={fw}:{fh}")
    elif fw or fh:
        pre.append(f"scale={fw or -2}:{fh or -2}")
    pre.append("format=rgba")
    if mode == "colorkey":
        pre.append(f"colorkey={key}:{sim:g}:{soft:g}")
    elif mode == "chromakey":
        pre.append(f"chromakey={key}:{sim:g}:{soft:g}")
    if opacity < 1.0 and mode != "blend":
        pre.append(f"colorchannelmixer=aa={opacity:g}")
    if start > 0 and not fg.is_image:
        pre.append(f"setpts=PTS-STARTPTS+{start:g}/TB")
    enable = f":enable='between(t,{start:g},{end:g})'" if end is not None else (
        f":enable='gte(t,{start:g})'" if start > 0 else "")
    bg_chain = "[0:v:0]null[bgv]"
    total = bg.duration or fg.duration
    hold = ""
    if dur_from == "foreground" and fg.duration and not fg.is_image:
        total = fg.duration + start
        extra = max(0.0, total - (bg.duration or 0))
        if extra > 0:
            bg_chain = f"[0:v:0]tpad=stop_mode=clone:stop_duration={extra:.3f}[bgv]"
    elif dur_from == "shortest" and fg.duration and not fg.is_image:
        total = min(bg.duration or 1e9, fg.duration + start)
    eof = "repeat" if fg.is_image else "pass"
    graph = [bg_chain, f"[1:v:0]{','.join(pre)}[fgv]"]
    if mode == "blend":
        graph.append(f"[bgv][fgv]blend=all_mode={blend_mode}:all_opacity={opacity:g}{enable}[ov]")
    else:
        graph.append(f"[bgv][fgv]overlay={x}:{y}:eof_action={eof}:format=auto{enable}[ov]")
    graph.append(f"[ov]{even_scale()},format=yuv420p[v]")

    maps = ["-map", "[v]"]
    a_src = {"background": bg.has_audio, "foreground": fg.has_audio}
    use = {"background": audio in ("background", "mix"), "foreground": audio in ("foreground", "mix")}
    srcs = [n for n in ("background", "foreground") if use[n] and a_src[n]]
    if len(srcs) == 2:
        delay = f",adelay={int(start * 1000)}:all=1" if start > 0 else ""
        graph.append(f"[0:a:0]anull[a0];[1:a:0]anull{delay}[a1];"
                     "[a0][a1]amix=inputs=2:duration=longest:normalize=0[a]")
        maps += ["-map", "[a]"]
    elif srcs:
        maps += ["-map", "0:a:0" if srcs[0] == "background" else "1:a:0"]
    argv = inp(bg.path) + inp(fg.path)
    argv += ["-filter_complex", ";".join(graph), *maps, *video_codec_args(ext)]
    if srcs:
        argv += audio_codec_args("opus" if ext == ".webm" else "aac")
    if total:
        argv += ["-t", f"{total:.3f}"]
    if ext in (".mp4", ".mov"):
        argv += ["-movflags", "+faststart"]
    return Plan([argv + out_args(out, limits["threads"])], total, {"mode": mode})


# ---- frames_extract -----------------------------------------------------------------------

def frames_extract(args: dict, staging: str, limits: dict) -> Plan:
    """Frames are written into a staging dir; the runner moves them into output_dir on success."""
    media = open_media(args.get("input"), "input")
    if not media.video:
        raise ArgError("input has no video stream")
    fmt = enum(args, "format", ("png", "jpg"), "png")
    fps = num(args, "fps", None, 0.01, 120)
    nth = num(args, "every_nth", None, 1, 100000, as_int=True)
    if fps and nth:
        raise ArgError("pass fps or every_nth, not both")
    start = num(args, "start", None, 0, 1e6)
    dur = num(args, "duration", None, 0.01, 1e6)
    cap = num(args, "max_frames", limits["max_frames"], 1, limits["max_frames"], as_int=True)
    argv = inp(media.path, *(["-ss", f"{start:g}"] if start else []))
    if dur:
        argv += ["-t", f"{dur:g}"]
    argv += ["-an", "-map", "0:v:0"]
    if fps:
        argv += ["-vf", f"fps={fps:g}"]
    elif nth and nth > 1:
        argv += ["-vf", f"select='not(mod(n,{nth}))'", "-fps_mode", "vfr"]
    argv += ["-frames:v", str(cap)]
    if fmt == "jpg":
        argv += ["-q:v", "2"]
    argv += ["-threads", str(limits["threads"]), "-y", paths.as_input_arg(os.path.join(staging, f"frame_%06d.{fmt}"))]
    return Plan([argv], dur or media.duration, finalize={"ext": f".{fmt}"})


# ---- frames_to_video ----------------------------------------------------------------------

_PATTERN_RE = re.compile(r"^[A-Za-z0-9_.\-]*%0[1-9]d[A-Za-z0-9_.\-]*\.(png|jpg|jpeg)$")


def frames_to_video(args: dict, out: str, limits: dict) -> Plan:
    folder = paths.resolve_input_dir(args.get("input_dir"), "input_dir")
    pattern = args.get("pattern", "frame_%06d.png")
    if not isinstance(pattern, str) or not _PATTERN_RE.match(pattern) or pattern.startswith("-"):
        raise ArgError("pattern must be a file name like frame_%06d.png (no folders, one %0Nd counter)")
    fps = num(args, "fps", None, 0.1, 240)
    if not fps:
        raise ArgError("fps is required")
    ext = require_ext(out, VIDEO_EXTS + (".gif",))
    rx = re.compile("^" + re.sub(r"%0(\d)d", lambda m: rf"(\d{{{m.group(1)},}})",
                                 re.escape(pattern).replace(r"\%", "%")) + "$")
    indexes = sorted(int(m.group(1)) for n in os.listdir(folder) if (m := rx.match(n)))
    if not indexes:
        raise ArgError(f"no files matching {pattern} in {folder}")
    crf = num(args, "crf", None, 0, 51, as_int=True)
    keep_alpha = bool(args.get("keep_alpha", False))
    audio = open_media(args["audio"], "audio") if args.get("audio") else None
    if audio and not audio.has_audio:
        raise ArgError("audio has no audio stream")
    if keep_alpha and ext not in (".webm", ".mov"):
        raise ArgError("keep_alpha needs a .webm or .mov output")
    argv = ["-framerate", f"{fps:g}", "-start_number", str(indexes[0]), "-protocol_whitelist",
            ffmpeg.PROTOCOL_WHITELIST, "-format_whitelist", ffmpeg.FORMAT_WHITELIST, "-i",
            paths.as_input_arg(os.path.join(folder, pattern))]
    if audio:
        argv += inp(audio.path)
    argv += ["-map", "0:v:0"] + (["-map", "1:a:0"] if audio else [])
    if ext == ".gif":
        argv += ["-vf", "split[a][b];[a]palettegen[p];[b][p]paletteuse"]
    elif keep_alpha and ext == ".webm":
        argv += ["-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-b:v", "0", "-crf",
                 str(32 if crf is None else crf), "-auto-alt-ref", "0"]
    elif keep_alpha:
        argv += ["-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le"]
    else:
        argv += ["-vf", even_scale(), *video_codec_args(ext, crf)]
    if audio and ext != ".gif":
        argv += [*audio_codec_args("opus" if ext == ".webm" else "aac"), "-shortest"]
    if ext in (".mp4", ".mov"):
        argv += ["-movflags", "+faststart"]
    return Plan([argv + out_args(out, limits["threads"])], len(indexes) / fps, {"frames": len(indexes)})


# ---- background_replace -------------------------------------------------------------------

def background_replace(args: dict, out: str, limits: dict) -> Plan:
    fg = open_media(args.get("foreground"), "foreground")
    ext = require_ext(out, VIDEO_EXTS)
    if not fg.video:
        raise ArgError("foreground has no video stream")
    method = enum(args, "method", ("matte", "difference"), "matte")
    fit = enum(args, "bg_fit", ("cover", "contain", "stretch"), "cover")
    audio = enum(args, "audio", ("foreground", "background", "none"), "foreground")
    thr = num(args, "threshold", 0.12, 0.0, 1.0)
    soft = num(args, "softness", 2.0, 0.0, 20.0)
    w, h = even(fg.size[0]), even(fg.size[1])
    fps, dur = fg.fps, fg.duration
    if not dur:
        raise ArgError("foreground has no known duration; every other input here loops forever, so "
                       "the output length is taken from the foreground (use a video, not an image)")
    bg_raw = args.get("background")
    argv = inp(fg.path)
    bg_media = None
    if isinstance(bg_raw, str) and bg_raw.startswith("color:"):
        col = color({"c": bg_raw[len("color:"):]}, "c", "black")
        argv += ["-f", "lavfi", "-i", f"color=c={col}:s={w}x{h}:r={fps:g}"]
        bg_chain = "[1:v:0]null[bgv]"
    else:
        bg_media = open_media(bg_raw, "background")
        if not bg_media.video:
            raise ArgError("background has no video or image stream")
        pre = ["-loop", "1", "-framerate", f"{fps:g}"] if bg_media.is_image else ["-stream_loop", "-1"]
        argv += inp(bg_media.path, *pre)
        if fit == "cover":
            fitf = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}"
        elif fit == "contain":
            fitf = f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2"
        else:
            fitf = f"scale={w}:{h}"
        bg_chain = f"[1:v:0]{fitf},setsar=1,fps={fps:g}[bgv]"
    graph = [bg_chain]
    if method == "matte":
        matte = open_media(args.get("matte"), "matte") if args.get("matte") else None
        if matte is None:
            raise ArgError("method=matte needs a matte (grayscale image or video, white = keep)")
        argv += inp(matte.path, *(["-loop", "1", "-framerate", f"{fps:g}"] if matte.is_image else []))
        graph.append(f"[2:v:0]scale={w}:{h},format=gray[alpha]")
        graph.append(f"[0:v:0]scale={w}:{h},format=rgba[fgc]")
    else:
        clean = open_media(args.get("clean_frame"), "clean_frame") if args.get("clean_frame") else None
        if clean is None:
            raise ArgError("method=difference needs clean_frame (an image of the empty background)")
        argv += inp(clean.path, *(["-loop", "1", "-framerate", f"{fps:g}"] if clean.is_image else []))
        lo = int(thr * 255)
        ramp = max(8, int(0.1 * 255))
        graph.append(f"[0:v:0]scale={w}:{h},format=rgb24,split[f1][f2]")
        graph.append(f"[2:v:0]scale={w}:{h},format=rgb24[cl]")
        graph.append("[f1][cl]blend=all_mode=difference,format=gray,"
                     f"lut=y='clip((val-{lo})*255/{ramp},0,255)'"
                     + (f",gblur=sigma={soft:g}" if soft > 0 else "") + "[alpha]")
        graph.append("[f2]format=rgba[fgc]")
    graph.append("[fgc][alpha]alphamerge[fga]")
    graph.append("[bgv][fga]overlay=0:0:format=auto:eof_action=pass[ov]")
    graph.append(f"[ov]{even_scale()},format=yuv420p[v]")
    maps = ["-map", "[v]"]
    if audio == "foreground" and fg.has_audio:
        maps += ["-map", "0:a:0"]
    elif audio == "background" and bg_media is not None and bg_media.has_audio:
        maps += ["-map", "1:a:0"]
    argv += ["-filter_complex", ";".join(graph), *maps, *video_codec_args(ext)]
    if len(maps) > 2:
        argv += audio_codec_args("opus" if ext == ".webm" else "aac")
    argv += ["-t", f"{dur:.3f}"]
    if ext in (".mp4", ".mov"):
        argv += ["-movflags", "+faststart"]
    return Plan([argv + out_args(out, limits["threads"])], dur, {"method": method})
