"""Remote (provider) generation jobs: validate, submit, poll, download.

State is one ``job.json`` per job under ``<data>/audio-video-tools/veo/<job_id>/`` (same reasoning as
``jobs.py``: core runs several workers, so a poll can land on any of them). Remote jobs are polled on
demand; nothing runs in the background. The provider is stored with the job, so the three tools stay
provider-neutral.
"""
from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path

from . import credentials, jobs, paths, providers

RETENTION_S = 7 * 24 * 3600
POLL_INTERVAL_S = 10.0
DEFAULT_PROVIDER = "veo"
IMAGE_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_PROMPT_CHARS = 4000
ASPECTS = ("16:9", "9:16")
DURATIONS = (4, 6, 8)
RESOLUTIONS = ("720p", "1080p")


class VeoError(Exception):
    """A refused or failed remote-job call; ``code`` is stable and leads the message."""

    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code


def veo_root() -> Path:
    return jobs.jobs_root().parent / "veo"


def _dir(job_id) -> Path:
    if not isinstance(job_id, str) or not jobs.JOB_ID_RE.match(job_id) or not (veo_root() / job_id).is_dir():
        raise VeoError("job_not_found", f"no generation job {job_id!r}")
    return veo_root() / job_id


def _load(job_id) -> dict:
    try:
        return json.loads((_dir(job_id) / "job.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise VeoError("job_not_found", f"job {job_id} has no readable state") from exc


def _save(spec: dict) -> None:
    d = veo_root() / spec["job_id"]
    tmp = d / "job.json.tmp"
    tmp.write_text(json.dumps(spec, indent=2), encoding="utf-8")
    os.replace(tmp, d / "job.json")


def _prune() -> None:
    root = veo_root()
    if not root.is_dir():
        return
    cutoff = time.time() - RETENTION_S
    for d in root.iterdir():
        try:
            if d.is_dir() and d.stat().st_mtime < cutoff:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            continue


def _wrap(call, *args):
    try:
        return call(*args)
    except (providers.ProviderError, credentials.CredentialError) as exc:
        raise VeoError(exc.code, str(exc).split(": ", 1)[-1]) from exc


def _int(value, name, allowed, default):
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)) or int(value) != value or int(value) not in allowed:
        raise VeoError("bad_argument", f"{name} must be one of {', '.join(map(str, allowed))}")
    return int(value)


def _image(path, what: str) -> dict:
    real = paths.resolve_input(path, what)
    mime = IMAGE_MIME.get(os.path.splitext(real)[1].lower())
    if not mime:
        raise VeoError("bad_argument", f"{what} must be one of {', '.join(IMAGE_MIME)}")
    if os.path.getsize(real) > MAX_IMAGE_BYTES:
        raise VeoError("bad_argument", f"{what} is larger than {MAX_IMAGE_BYTES // (1024 * 1024)} MiB")
    with open(real, "rb") as f:
        return providers.get(DEFAULT_PROVIDER).encode_image(f.read(), mime)


def generate(args: dict, lim: dict) -> dict:
    prompt = args.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > MAX_PROMPT_CHARS:
        raise VeoError("bad_argument", f"prompt must be 1-{MAX_PROMPT_CHARS} characters")
    aspect = args.get("aspect_ratio", "16:9")
    if aspect not in ASPECTS:
        raise VeoError("bad_argument", f"aspect_ratio must be one of {', '.join(ASPECTS)}")
    duration = _int(args.get("duration_s"), "duration_s", DURATIONS, 8)
    resolution = args.get("resolution")
    if resolution is not None and resolution not in RESOLUTIONS:
        raise VeoError("bad_argument", f"resolution must be one of {', '.join(RESOLUTIONS)}")
    negative = args.get("negative_prompt")
    if negative is not None and (not isinstance(negative, str) or len(negative) > MAX_PROMPT_CHARS):
        raise VeoError("bad_argument", "negative_prompt must be a string")
    model = args.get("model") or lim["veo_model"]
    refs_in = args.get("reference_images") or []
    if not isinstance(refs_in, list) or len(refs_in) > 3 or not all(isinstance(p, str) for p in refs_in):
        raise VeoError("bad_argument", "reference_images must be a list of at most 3 image paths")
    if args.get("input_image") and refs_in:
        raise VeoError("bad_argument", "input_image and reference_images cannot be combined")
    if (refs_in or resolution == "1080p") and duration != 8:
        raise VeoError("bad_argument", "reference_images and resolution=1080p require duration_s=8")

    provider = providers.get(DEFAULT_PROVIDER)
    key = _wrap(credentials.api_key, lim["gemini_api_key_secret"], "Gemini")  # before touching any file
    req = {"prompt": prompt, "aspect_ratio": aspect, "duration_s": duration, "resolution": resolution,
           "negative_prompt": negative, "model": model,
           "image": _image(args["input_image"], "input_image") if args.get("input_image") else None,
           "reference_images": [_image(p, "reference_images") for p in refs_in]}
    remote_id = _wrap(provider.submit, req, key)
    _prune()
    job_id = jobs.new_job_id()
    (veo_root() / job_id).mkdir(parents=True)
    _save({"job_id": job_id, "provider": provider.name, "remote_id": remote_id, "status": "running",
           "model": model, "prompt": prompt[:200], "aspect_ratio": aspect, "duration_s": duration,
           "resolution": resolution, "has_input_image": bool(req["image"]),
           "reference_count": len(req["reference_images"]), "started_at": time.time()})
    return _public(_load(job_id))


def _public(spec: dict) -> dict:
    out = {k: spec.get(k) for k in ("job_id", "provider", "status", "model", "aspect_ratio", "duration_s",
                                    "resolution", "output")}
    out["elapsed_s"] = round(time.time() - spec.get("started_at", time.time()), 1)
    if spec.get("error"):
        out["error"] = spec["error"]
    if spec["status"] == "running":
        out["hint"] = f"call av_veo_status with job_id {spec['job_id']} (generation usually takes minutes)"
    elif spec["status"] == "succeeded":
        out["hint"] = f"call av_veo_download with job_id {spec['job_id']} and an output path (.mp4)"
    return out


def _refresh(spec: dict, lim: dict) -> dict:
    if spec["status"] != "running":
        return spec
    provider = _wrap(providers.get, spec["provider"])
    key = _wrap(credentials.api_key, lim["gemini_api_key_secret"], "Gemini")
    verdict = _wrap(provider.poll, spec["remote_id"], key)
    if verdict["state"] != "running":
        spec = {**spec, "status": verdict["state"], "error": verdict.get("error"),
                "result": verdict.get("result"), "finished_at": time.time()}
        _save(spec)
    return spec


def status(job_id, wait_s: float, lim: dict) -> dict:
    spec = _load(job_id)
    deadline = time.time() + wait_s
    while True:
        spec = _refresh(spec, lim)
        if spec["status"] != "running" or time.time() >= deadline:
            return _public(spec)
        time.sleep(min(POLL_INTERVAL_S, max(0.0, deadline - time.time())))


def download(job_id, output, overwrite: bool, lim: dict) -> dict:
    spec = _refresh(_load(job_id), lim)
    if spec["status"] != "succeeded":
        raise VeoError("not_ready", f"job {job_id} is {spec['status']}"
                       + (f": {spec.get('error')}" if spec.get("error") else "; poll av_veo_status"))
    if os.path.splitext(output or "")[1].lower() != ".mp4":
        raise VeoError("format_not_allowed", "output must be a .mp4 path")
    final = paths.resolve_output(output, bool(overwrite))
    partial = jobs.partial_path(final, job_id)
    key = _wrap(credentials.api_key, lim["gemini_api_key_secret"], "Gemini")
    try:
        size = _wrap(_wrap(providers.get, spec["provider"]).fetch, spec["result"], key, partial)
        os.replace(partial, final)
    except BaseException:
        try:
            os.unlink(partial)
        except OSError:
            pass
        raise
    _save({**spec, "output": final})
    return {"job_id": job_id, "status": "downloaded", "output": final, "bytes": size,
            "hint": "av_probe the file before the next step"}
