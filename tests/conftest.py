"""Shared fixtures: an isolated workspace dir (.tmp + mapped folders) and generated media."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from audio_video_tools_app import ffmpeg, paths  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def pinned_ffmpeg(tmp_path_factory):
    """Make sure the pinned ffmpeg is installed (the installer is code under test).

    The shared release workflow runs pytest without any ffmpeg on the runner; install it into a
    throwaway AW_WORKSPACE_HOME when the current one has none.
    """
    mp = pytest.MonkeyPatch()
    try:
        ffmpeg.binary("ffprobe")
    except ffmpeg.FfmpegMissing:
        home = tmp_path_factory.mktemp("aw-home")
        mp.setenv("AW_WORKSPACE_HOME", str(home))
        subprocess.run([sys.executable, "-I", str(ROOT / "scripts" / "install_ffmpeg.py")],
                       check=True, timeout=600)
    yield
    mp.undo()


@pytest.fixture
def ws(tmp_path, monkeypatch):
    """A fake workspace: <tmp>/ws/.tmp, an rw mapped folder and an ro mapped folder."""
    base = tmp_path / "ws"
    (base / ".tmp").mkdir(parents=True)
    rw, ro = tmp_path / "rw-folder", tmp_path / "ro-folder"
    rw.mkdir()
    ro.mkdir()
    monkeypatch.setenv("AW_WORKSPACE_CONTAINER_DIR", str(base))
    folders = [{"name": "rw", "path": str(rw), "mode": "rw"},
               {"name": "ro", "path": str(ro), "mode": "ro"}]
    paths.set_folders_source(lambda: folders)
    yield {"base": base, "tmp": base / ".tmp", "rw": rw, "ro": ro, "folders": folders}
    paths.set_folders_source(None)


def make_media(dest: Path, video: bool = True, audio: bool = True, seconds: float = 1.0,
               size: str = "64x64") -> Path:
    """Generate a tiny clip with lavfi sources (no binary fixtures in git)."""
    argv = [ffmpeg.binary("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y"]
    if video:
        argv += ["-f", "lavfi", "-i", f"testsrc=d={seconds}:s={size}:r=24"]
    if audio:
        argv += ["-f", "lavfi", "-i", f"sine=d={seconds}"]
    if video:
        argv += ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
    if audio:
        argv += ["-c:a", "aac"]
    argv.append(str(dest))
    subprocess.run(argv, check=True, capture_output=True, timeout=60)
    return dest


@pytest.fixture
def clip(ws):
    return make_media(ws["tmp"] / "clip.mp4")
