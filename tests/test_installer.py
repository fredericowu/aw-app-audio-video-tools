"""scripts/install_ffmpeg.py: idempotence, sha verification, unsafe archives (offline, file:// URLs)."""
from __future__ import annotations

import hashlib
import io
import json
import os
import tarfile
from pathlib import Path

import install_ffmpeg as inst
import pytest

FAKE = "#!/bin/sh\necho ffmpeg fake 1.0\n"


def make_archive(path: Path, members: dict[str, str], extra=None) -> str:
    with tarfile.open(path, "w:gz") as tar:
        for name, text in members.items():
            data = text.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o644
            tar.addfile(info, io.BytesIO(data))
        if extra:
            extra(tar)
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("AW_WORKSPACE_HOME", str(home))
    monkeypatch.setattr(inst, "machine", lambda: "x86_64")
    return home


def write_lock(tmp_path, monkeypatch, url, sha):
    lock = tmp_path / "lock.json"
    lock.write_text(json.dumps({"ffmpeg_version": "9.9", "arch": {"x86_64": {"url": url, "sha256": sha}}}))
    monkeypatch.setattr(inst, "LOCK", lock)


def test_real_lock_has_both_arches_and_pins():
    lock = json.loads((Path(inst.__file__).parent.parent / "ffmpeg.lock.json").read_text())
    assert set(lock["arch"]) == {"x86_64", "aarch64"}
    for entry in lock["arch"].values():
        assert len(entry["sha256"]) == 64 and entry["url"].startswith("https://github.com/fredericowu/")


def test_install_then_idempotent(env, tmp_path, monkeypatch, capsys):
    arc = tmp_path / "a.tar.gz"
    sha = make_archive(arc, {"ffmpeg": FAKE, "ffprobe": FAKE})
    write_lock(tmp_path, monkeypatch, arc.as_uri(), sha)
    assert inst.main() == 0
    exe = env / "data" / "audio-video-tools" / "ffmpeg" / "9.9-x86_64" / "ffmpeg"
    assert os.access(exe, os.X_OK)
    assert (env / "bin" / "aw-ffmpeg").resolve() == exe.resolve()
    assert (env / "bin" / "aw-ffprobe").is_symlink()
    arc.unlink()  # a second run must not need the network/archive
    assert inst.main() == 0
    assert "already installed" in capsys.readouterr().out


def test_sha_mismatch_installs_nothing(env, tmp_path, monkeypatch):
    arc = tmp_path / "a.tar.gz"
    make_archive(arc, {"ffmpeg": FAKE, "ffprobe": FAKE})
    write_lock(tmp_path, monkeypatch, arc.as_uri(), "0" * 64)
    with pytest.raises(SystemExit, match="sha256 mismatch"):
        inst.main()
    assert not (env / "data" / "audio-video-tools" / "ffmpeg" / "9.9-x86_64").exists()
    assert not (env / "bin" / "aw-ffmpeg").exists()


def test_broken_binary_is_rejected(env, tmp_path, monkeypatch):
    arc = tmp_path / "a.tar.gz"
    sha = make_archive(arc, {"ffmpeg": "#!/bin/sh\nexit 1\n", "ffprobe": FAKE})
    write_lock(tmp_path, monkeypatch, arc.as_uri(), sha)
    with pytest.raises(SystemExit, match="does not run"):
        inst.main()


def test_unsafe_archive_members_are_rejected(env, tmp_path, monkeypatch):
    arc = tmp_path / "a.tar.gz"
    sha = make_archive(arc, {"../evil": "x", "ffmpeg": FAKE, "ffprobe": FAKE})
    write_lock(tmp_path, monkeypatch, arc.as_uri(), sha)
    with pytest.raises(SystemExit, match="unsafe path"):
        inst.main()

    def add_link(tar):
        info = tarfile.TarInfo("ln")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc/passwd"
        tar.addfile(info)

    arc2 = tmp_path / "b.tar.gz"
    sha2 = make_archive(arc2, {"ffmpeg": FAKE, "ffprobe": FAKE}, extra=add_link)
    write_lock(tmp_path, monkeypatch, arc2.as_uri(), sha2)
    with pytest.raises(SystemExit, match="unsupported member"):
        inst.main()


def test_reinstall_replaces_a_broken_existing_dir(env, tmp_path, monkeypatch):
    target = env / "data" / "audio-video-tools" / "ffmpeg" / "9.9-x86_64"
    target.mkdir(parents=True)
    (target / "ffmpeg").write_text("garbage")
    arc = tmp_path / "a.tar.gz"
    sha = make_archive(arc, {"ffmpeg": FAKE, "ffprobe": FAKE})
    write_lock(tmp_path, monkeypatch, arc.as_uri(), sha)
    assert inst.main() == 0
    assert inst.works(target)


def test_machine_and_home(monkeypatch):
    monkeypatch.undo()
    monkeypatch.setattr(inst.platform, "machine", lambda: "arm64")
    assert inst.machine() == "aarch64"
    monkeypatch.setattr(inst.platform, "machine", lambda: "riscv64")
    with pytest.raises(SystemExit, match="unsupported"):
        inst.machine()
    monkeypatch.delenv("AW_WORKSPACE_HOME", raising=False)
    assert inst.home() == Path.home() / ".aw-workspace"
