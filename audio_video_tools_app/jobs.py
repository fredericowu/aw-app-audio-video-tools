"""On-disk jobs. State lives in files because core runs several workers: a status poll can land
on any of them, and a job must outlive the worker that started it.

<jobs_root>/<job_id>/  job.json (spec) | pid | progress.txt | stderr.log | result.json (verdict)
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from . import ffmpeg
from .runner import _discard
from .runner import write_result as runner_write_result

JOB_ID_RE = re.compile(r"^[0-9a-f]{12}$")
RETENTION_S = 24 * 3600
RUNNER = Path(__file__).resolve().with_name("runner.py")
WAIT_DEFAULT, WAIT_MAX = 45, 240


class JobError(Exception):
    """A job that cannot start or be addressed (busy, unknown id, low disk)."""

    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code


@dataclass
class Plan:
    """What an op builder returns: ffmpeg argument lists (no binary) and context."""
    argvs: list[list[str]]
    expected_duration_s: float | None = None
    result_extra: dict = field(default_factory=dict)
    finalize: dict | None = None  # frames tools: {"ext": ".png"} moves staged files into place


def jobs_root() -> Path:
    home = os.environ.get("AW_WORKSPACE_HOME") or str(Path.home() / ".aw-workspace")
    return Path(home) / "data" / "audio-video-tools" / "jobs"


def job_dir(job_id: str) -> Path:
    if not isinstance(job_id, str) or not JOB_ID_RE.match(job_id):
        raise JobError("job_not_found", f"{job_id!r} is not a job id")
    path = jobs_root() / job_id
    if not path.is_dir():
        raise JobError("job_not_found", f"no job {job_id}")
    return path


def _read(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _pid_alive(job_id: str, pid: int) -> bool:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        cmd = Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="replace")
    except OSError:
        return False
    state = stat.rsplit(")", 1)[-1].split()[0] if ")" in stat else "?"
    return state != "Z" and "runner.py" in cmd and job_id in cmd


def _pid(d: Path) -> int | None:
    try:
        return int((d / "pid").read_text().strip())
    except (OSError, ValueError):
        return None


def _progress(d: Path, expected: float | None) -> dict:
    out: dict = {}
    try:
        for line in (d / "progress.txt").read_text().splitlines()[-40:]:
            key, _, value = line.partition("=")
            out[key] = value
    except OSError:
        return {}
    try:
        secs = int(out.get("out_time_us", out.get("out_time_ms", "0"))) / 1_000_000
    except ValueError:
        secs = 0.0
    prog = {"out_time_s": round(max(secs, 0.0), 2), "speed": out.get("speed", "").strip() or None}
    if expected:
        prog["percent"] = round(min(100.0, 100 * secs / expected), 1)
    return prog


def state(job_id: str) -> dict:
    """Current verdict or live progress, from disk only."""
    d = job_dir(job_id)
    result = _read(d / "result.json")
    if result:
        return result
    spec = _read(d / "job.json") or {}
    pid = _pid(d)
    base = {"job_id": job_id, "tool": spec.get("tool"), "output": spec.get("final")}
    if pid is not None and _pid_alive(job_id, pid):
        return {**base, "status": "running", "progress": _progress(d, spec.get("expected_duration_s")),
                "elapsed_s": round(time.time() - spec.get("started_at", time.time()), 1),
                "hint": f"call av_job_status with job_id {job_id}"}
    if pid is None and time.time() - spec.get("started_at", 0) < 5:
        return {**base, "status": "running", "progress": {}, "hint": f"call av_job_status with job_id {job_id}"}
    # Runner gone and no verdict: the container was recreated mid-job, or the runner crashed.
    partial = spec.get("partial")
    if partial:
        _discard(partial)
    return {**base, "status": "interrupted", "error": "the job process is gone without a result "
            "(core was restarted or the runner crashed)", "stderr_tail": _tail(d / "stderr.log")}


def _tail(path: Path, n: int = 20) -> str:
    try:
        return "\n".join(path.read_text(errors="replace").splitlines()[-n:])
    except OSError:
        return ""


def running_jobs() -> list[dict]:
    out = []
    root = jobs_root()
    if not root.is_dir():
        return out
    for d in root.iterdir():
        if JOB_ID_RE.match(d.name) and not (d / "result.json").exists():
            st = state(d.name)
            if st["status"] == "running":
                out.append({"job_id": d.name, "tool": st.get("tool"), "output": st.get("output"),
                            "progress": st.get("progress")})
    return out


def prune() -> None:
    root = jobs_root()
    if not root.is_dir():
        return
    cutoff = time.time() - RETENTION_S
    for d in root.iterdir():
        try:
            if JOB_ID_RE.match(d.name) and d.stat().st_mtime < cutoff and not any(
                    j["job_id"] == d.name for j in running_jobs()):
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            continue


def new_job_id() -> str:
    return uuid.uuid4().hex[:12]


def partial_path(final: str, job_id: str) -> str:
    stem, ext = os.path.splitext(os.path.basename(final))
    return os.path.join(os.path.dirname(final), f".{stem}.{job_id}.partial{ext}")


def start(tool: str, job_id: str, final: str, partial: str, overwrite: bool, plan: Plan,
          limits: dict) -> None:
    prune()
    if len(running_jobs()) >= limits["max_concurrent_jobs"]:
        raise JobError("busy", f"{limits['max_concurrent_jobs']} jobs are already running; "
                       "wait for one (av_job_list) or cancel it (av_job_cancel)")
    root = jobs_root()
    root.mkdir(parents=True, exist_ok=True)
    need = limits["min_free_disk_mb"] * 1024 * 1024
    for where in {root, Path(final).parent}:
        if shutil.disk_usage(where).free < need:
            raise JobError("disk_low", f"less than {limits['min_free_disk_mb']} MiB free under {where}")
    d = root / job_id
    d.mkdir(exist_ok=True)
    spec = {
        "job_id": job_id, "tool": tool, "argvs": plan.argvs, "partial": partial, "finalize": plan.finalize,
        "final": final, "overwrite": overwrite, "timeout_s": limits["job_timeout_s"],
        "nice": limits["nice"], "ffmpeg": ffmpeg.binary("ffmpeg"), "ffprobe": ffmpeg.binary("ffprobe"),
        "format_whitelist": ffmpeg.FORMAT_WHITELIST, "expected_duration_s": plan.expected_duration_s,
        "result_extra": plan.result_extra, "started_at": time.time(),
    }
    (d / "job.json").write_text(json.dumps(spec, indent=2), encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "AW_WORKSPACE_HOME", "LANG")}
    subprocess.Popen([sys.executable, "-I", str(RUNNER), str(d)], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                     env=env, cwd=str(d))


def wait(job_id: str, wait_s: float) -> dict:
    """Poll the on-disk state for up to wait_s seconds; returns the verdict or running."""
    deadline = time.time() + wait_s
    while True:
        st = state(job_id)
        if st["status"] != "running" or time.time() >= deadline:
            return st
        time.sleep(0.25)


def clamp_wait(value) -> float:
    if value is None:
        return WAIT_DEFAULT
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise JobError("bad_argument", "wait_s must be a number of seconds")
    return float(max(0, min(WAIT_MAX, value)))


def cancel(job_id: str) -> dict:
    d = job_dir(job_id)
    st = state(job_id)
    if st["status"] != "running":
        return {**st, "note": "job was not running"}
    spec = _read(d / "job.json") or {}
    pid = _pid(d)
    if pid is not None:
        try:
            os.killpg(os.getpgid(pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
        for _ in range(20):
            if not _pid_alive(job_id, pid):
                break
            time.sleep(0.15)
        else:
            try:
                os.killpg(os.getpgid(pid), signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
    if not (d / "result.json").exists():
        # The runner died before it could record the cancel itself.
        runner_write_result(str(d), {"status": "cancelled", "job_id": job_id})
    if spec.get("partial"):
        _discard(spec["partial"])
    return state(job_id)


def listing(limit: int = 20) -> list[dict]:
    root = jobs_root()
    if not root.is_dir():
        return []
    dirs = sorted((d for d in root.iterdir() if JOB_ID_RE.match(d.name)),
                  key=lambda p: p.stat().st_mtime, reverse=True)[: max(1, min(100, limit))]
    out = []
    for d in dirs:
        st = state(d.name)
        out.append({k: st.get(k) for k in ("job_id", "tool", "status", "output", "elapsed_s")})
    return out

