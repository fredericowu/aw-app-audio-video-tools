"""Detached job process: ``python -I runner.py <job_dir>``.

Stdlib only and import-free of the rest of the package, so it runs as a plain script in its own
session. It reads ``job.json``, runs each ffmpeg step, enforces the hard timeout, renames the
``.partial`` output to its final name and writes ``result.json`` (first writer wins, so a cancel
and a finishing runner cannot both record a verdict).
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time

STDERR_TAIL_LINES = 20


def read_json(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def write_result(job_dir: str, doc: dict) -> bool:
    """Atomically create result.json; False when a verdict already exists."""
    tmp = os.path.join(job_dir, f".result.{os.getpid()}.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=2)
    try:
        os.link(tmp, os.path.join(job_dir, "result.json"))
        return True
    except FileExistsError:
        return False
    finally:
        os.unlink(tmp)


def tail(path: str, n: int = STDERR_TAIL_LINES) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return "\n".join(fh.read().splitlines()[-n:])
    except OSError:
        return ""


def _fps(value: str | None) -> float | None:
    try:
        num, _, den = (value or "").partition("/")
        return round(float(num) / float(den or 1), 3) if float(den or 1) else None
    except ValueError:
        return None


def summarize_probe(doc: dict) -> dict:
    fmt = doc.get("format") or {}
    streams = []
    for s in doc.get("streams") or []:
        entry = {"type": s.get("codec_type"), "codec": s.get("codec_name")}
        if s.get("codec_type") == "video":
            entry.update(width=s.get("width"), height=s.get("height"), fps=_fps(s.get("avg_frame_rate")))
        elif s.get("codec_type") == "audio":
            entry.update(sample_rate=s.get("sample_rate"), channels=s.get("channels"))
        streams.append(entry)
    try:
        duration = round(float(fmt.get("duration")), 3)
    except (TypeError, ValueError):
        duration = None
    return {"format": fmt.get("format_name"), "duration_s": duration, "streams": streams}


def probe_output(job: dict, real_path: str) -> dict | None:
    argv = [job["ffprobe"], "-v", "error", "-protocol_whitelist", "file", "-format_whitelist",
            job["format_whitelist"], "-print_format", "json", "-show_format", "-show_streams",
            f"file:{real_path}"]
    try:
        out = subprocess.run(argv, capture_output=True, text=True, timeout=30, check=False)
        return summarize_probe(json.loads(out.stdout)) if out.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None


def kill_child(proc: subprocess.Popen) -> None:
    """Stop one ffmpeg child (the runner shares its process group with it, so no killpg here)."""
    for stop in (proc.terminate, proc.kill):
        if proc.poll() is not None:
            return
        stop()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            continue


def run(job_dir: str) -> int:
    job = read_json(os.path.join(job_dir, "job.json"))
    started = time.time()
    with open(os.path.join(job_dir, "pid"), "w", encoding="utf-8") as fh:
        fh.write(str(os.getpid()))
    stderr_log = os.path.join(job_dir, "stderr.log")
    partial, final = job["partial"], job["final"]
    deadline = started + job["timeout_s"]
    current: list[subprocess.Popen] = []

    def on_term(_sig, _frame):
        for proc in current:
            kill_child(proc)
        _discard(partial)
        write_result(job_dir, {"status": "cancelled", "job_id": job["job_id"],
                               "elapsed_s": round(time.time() - started, 1)})
        os._exit(0)

    signal.signal(signal.SIGTERM, on_term)
    try:
        os.setpriority(os.PRIO_PGRP, 0, int(job.get("nice", 0)))
    except (OSError, AttributeError):
        pass

    def fail(error: str) -> int:
        _discard(partial)
        write_result(job_dir, {"status": "failed", "job_id": job["job_id"], "error": error,
                               "stderr_tail": tail(stderr_log),
                               "elapsed_s": round(time.time() - started, 1)})
        return 1

    if job.get("finalize"):
        os.makedirs(partial, exist_ok=True)  # staging dir: made here, so a job that never starts leaves none
    progress = os.path.join(job_dir, "progress.txt")
    for index, argv in enumerate(job["argvs"]):
        full = [job["ffmpeg"], "-hide_banner", "-nostdin", "-nostats", "-loglevel", "error",
                "-progress", f"file:{progress}", *argv]
        with open(stderr_log, "a", encoding="utf-8") as err:
            err.write(f"# step {index + 1}/{len(job['argvs'])}\n")
            err.flush()
            proc = subprocess.Popen(full, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=err)
            current.append(proc)
            while proc.poll() is None:
                if time.time() > deadline:
                    kill_child(proc)
                    return fail(f"timeout: exceeded job_timeout_s={job['timeout_s']}")
                time.sleep(0.2)
        if proc.returncode != 0:
            return fail(f"ffmpeg exited with status {proc.returncode} on step {index + 1}")

    if job.get("finalize"):
        extra, err = finalize_frames(job, job["finalize"])
        if err:
            return fail(err)
        write_result(job_dir, {"status": "succeeded", "job_id": job["job_id"], **extra,
                               "elapsed_s": round(time.time() - started, 1)})
        return 0
    if not os.path.isfile(partial) or os.path.getsize(partial) == 0:
        return fail("ffmpeg finished but produced no output")
    if os.path.lexists(final) and not job.get("overwrite"):
        return fail("output_exists: the output appeared while the job ran")
    os.replace(partial, final)
    write_result(job_dir, {
        "status": "succeeded", "job_id": job["job_id"], "output": final,
        "size_bytes": os.path.getsize(final), "elapsed_s": round(time.time() - started, 1),
        "probe": probe_output(job, final), **(job.get("result_extra") or {}),
    })
    return 0


def _discard(path: str) -> None:
    """Remove a partial file or a frames staging directory."""
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path, ignore_errors=True)
        return
    try:
        os.unlink(path)
    except OSError:
        pass


def finalize_frames(job: dict, spec: dict) -> tuple[dict | None, str | None]:
    """Move staged frame_*.<ext> files into the output directory. Returns (extra, error)."""
    staging, dest, ext = job["partial"], job["final"], spec["ext"]
    names = sorted(n for n in os.listdir(staging) if n.startswith("frame_") and n.endswith(ext))
    if not names:
        return None, "ffmpeg finished but produced no frames"
    clash = [n for n in names if os.path.lexists(os.path.join(dest, n))]
    if clash and not job.get("overwrite"):
        return None, f"output_exists: {len(clash)} frame file(s) already exist in the output_dir " \
                     f"(first: {clash[0]}); pass overwrite=true to replace them"
    for name in names:
        os.replace(os.path.join(staging, name), os.path.join(dest, name))
    shutil.rmtree(staging, ignore_errors=True)
    return {"output_dir": dest, "count": len(names), "first": os.path.join(dest, names[0]),
            "last": os.path.join(dest, names[-1])}, None


if __name__ == "__main__":
    sys.exit(run(sys.argv[1]))
