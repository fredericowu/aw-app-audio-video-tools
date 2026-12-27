"""Stdlib-only installer for the pinned static ffmpeg/ffprobe (see ffmpeg.lock.json)."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

LOCK = Path(__file__).resolve().parent.parent / "ffmpeg.lock.json"
DOWNLOAD_TIMEOUT_S = 120
ARCH_ALIASES = {"x86_64": "x86_64", "amd64": "x86_64", "aarch64": "aarch64", "arm64": "aarch64"}


def home() -> Path:
    return Path(os.environ.get("AW_WORKSPACE_HOME") or Path.home() / ".aw-workspace")


def machine() -> str:
    arch = ARCH_ALIASES.get(platform.machine().lower())
    if not arch:
        raise SystemExit(f"unsupported architecture: {platform.machine()}")
    return arch


def target_dir(version: str, arch: str) -> Path:
    return home() / "data" / "audio-video-tools" / "ffmpeg" / f"{version}-{arch}"


def works(directory: Path) -> bool:
    for name in ("ffmpeg", "ffprobe"):
        exe = directory / name
        try:
            subprocess.run([str(exe), "-version"], check=True, capture_output=True, timeout=20)
        except (OSError, subprocess.SubprocessError):
            return False
    return True


def link(directory: Path) -> None:
    bin_dir = home() / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    for src, dst in (("ffmpeg", "aw-ffmpeg"), ("ffprobe", "aw-ffprobe")):
        tmp = bin_dir / f".{dst}.tmp"
        tmp.unlink(missing_ok=True)
        tmp.symlink_to(directory / src)
        os.replace(tmp, bin_dir / dst)


def download(url: str, sha256: str, dest: Path) -> None:
    digest = hashlib.sha256()
    with urllib.request.urlopen(url, timeout=DOWNLOAD_TIMEOUT_S) as resp, open(dest, "wb") as out:  # noqa: S310
        for chunk in iter(lambda: resp.read(1 << 20), b""):
            digest.update(chunk)
            out.write(chunk)
    if digest.hexdigest() != sha256:
        raise SystemExit(f"sha256 mismatch for {url}: got {digest.hexdigest()}, want {sha256}")


def safe_extract(archive: Path, dest: Path) -> None:
    with tarfile.open(archive, "r:gz") as tar:
        root = dest.resolve()
        for member in tar.getmembers():
            target = (dest / member.name).resolve()
            if not (target == root or str(target).startswith(str(root) + os.sep)):
                raise SystemExit(f"unsafe path in archive: {member.name}")
            if member.issym() or member.islnk() or member.isdev():
                raise SystemExit(f"unsupported member in archive: {member.name}")
        tar.extractall(dest)  # noqa: S202 - members validated above


def main() -> int:
    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    version = lock["ffmpeg_version"]
    arch = machine()
    final = target_dir(version, arch)
    if works(final):
        link(final)
        print(f"ffmpeg {version} ({arch}) already installed at {final}")
        return 0
    entry = lock["arch"][arch]
    final.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=final.parent, prefix=".install-") as tmp:
        tmp_dir = Path(tmp)
        archive = tmp_dir / "ffmpeg.tar.gz"
        download(entry["url"], entry["sha256"], archive)
        staged = tmp_dir / "staged"
        staged.mkdir()
        safe_extract(archive, staged)
        for name in ("ffmpeg", "ffprobe"):
            (staged / name).chmod(0o755)
        if not works(staged):
            raise SystemExit("downloaded ffmpeg does not run on this host")
        if final.exists():
            shutil.rmtree(final)
        os.replace(staged, final)
    link(final)
    print(f"installed ffmpeg {version} ({arch}) at {final}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
