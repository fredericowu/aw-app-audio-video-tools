"""The one path resolver. Every caller-supplied path goes through here before ffmpeg sees it.

Read roots: <workspace>/.tmp plus every mapped folder. Write roots: <workspace>/.tmp plus
mapped folders with mode "rw". Containment is realpath + commonpath, which refuses ``..``
and symlink escapes alike. Paths must be absolute.
"""
from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

OUTPUT_EXTENSIONS = (
    ".mp4", ".mov", ".mkv", ".webm", ".m4a", ".mp3", ".wav", ".flac", ".ogg", ".opus",
    ".gif", ".png", ".jpg",
)


class PathError(Exception):
    """A refused path. ``code`` is one of the stable error codes below."""

    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code


def workspace_dir() -> str:
    return os.environ.get("AW_WORKSPACE_CONTAINER_DIR") or "/opt/aw-workspace"


def tmp_root() -> str:
    return os.path.realpath(os.path.join(workspace_dir(), ".tmp"))


def _core_folders() -> list[dict]:
    from src.api.folders import list_folders  # core process only

    return list_folders()


_folders_source: Callable[[], list[dict]] = _core_folders


def set_folders_source(source: Callable[[], list[dict]] | None) -> None:
    """Tests and standalone mode inject the mapped-folder list."""
    global _folders_source
    _folders_source = source or _core_folders


def mapped_folders() -> list[dict]:
    try:
        return [f for f in _folders_source() if isinstance(f, dict) and f.get("path")]
    except Exception:  # noqa: BLE001 - no core (or no DB): only .tmp is reachable
        return []


def roots() -> dict:
    """{"read": [...], "write": [...]} as realpaths, recomputed on every call."""
    tmp = tmp_root()
    read, write = [tmp], [tmp]
    for folder in mapped_folders():
        real = os.path.realpath(str(folder["path"]))
        if real not in read:
            read.append(real)
        if folder.get("mode") == "rw" and real not in write:
            write.append(real)
    return {"read": read, "write": write}


def _inside(real: str, root: str) -> bool:
    try:
        return os.path.commonpath([real, root]) == root
    except ValueError:
        return False


def _describe(rs: dict) -> str:
    return ", ".join(rs["read"])


def _absolute(value, what: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise PathError("path_not_allowed", f"{what} must be a non-empty absolute path string")
    if not os.path.isabs(value):
        raise PathError("path_not_allowed", f"{value!r} is not an absolute path ({what})")
    return value


def resolve_input(value, what: str = "input") -> str:
    """An existing regular file inside a read root; returns its realpath."""
    rs = roots()
    real = os.path.realpath(_absolute(value, what))
    if not any(_inside(real, root) for root in rs["read"]):
        raise PathError("path_not_allowed", f"{value} is outside the allowed roots ({_describe(rs)})")
    if not os.path.isfile(real):
        raise PathError("input_not_found", f"{value} is not an existing regular file")
    return real


def resolve_input_dir(value, what: str = "input_dir") -> str:
    rs = roots()
    real = os.path.realpath(_absolute(value, what))
    if not any(_inside(real, root) for root in rs["read"]):
        raise PathError("path_not_allowed", f"{value} is outside the allowed roots ({_describe(rs)})")
    if not os.path.isdir(real):
        raise PathError("input_not_found", f"{value} is not an existing directory")
    return real


def resolve_output_dir(value, what: str = "output_dir", create: bool = True) -> str:
    """A directory inside a write root (created when missing)."""
    rs = roots()
    real = os.path.realpath(_absolute(value, what))
    _require_writable(value, real, rs)
    if create:
        os.makedirs(real, exist_ok=True)
    return real


def _require_writable(value, real: str, rs: dict) -> None:
    if any(_inside(real, root) for root in rs["write"]):
        return
    if any(_inside(real, root) for root in rs["read"]):
        raise PathError("path_read_only", f"{value} is in a read-only mapped folder")
    raise PathError("path_not_allowed", f"{value} is outside the allowed roots ({_describe(rs)})")


def resolve_output(value, overwrite: bool = False, what: str = "output") -> str:
    """A new file path inside a write root with an allowed extension; returns the final path."""
    rs = roots()
    raw = _absolute(value, what)
    ext = os.path.splitext(raw)[1].lower()
    if ext not in OUTPUT_EXTENSIONS:
        raise PathError("format_not_allowed", f"{what} extension {ext or '(none)'!r} is not one of "
                        f"{', '.join(OUTPUT_EXTENSIONS)}")
    name = os.path.basename(raw)
    if not name or name.startswith("-"):
        raise PathError("path_not_allowed", f"{what} file name {name!r} is not allowed")
    parent = os.path.realpath(os.path.dirname(raw))
    _require_writable(value, parent, rs)
    final = os.path.join(parent, name)
    if os.path.lexists(final) and not overwrite:
        raise PathError("output_exists", f"{value} already exists (pass overwrite=true to replace it)")
    if os.path.isdir(final):
        raise PathError("output_exists", f"{value} is a directory")
    os.makedirs(parent, exist_ok=True)
    return final


def as_input_arg(real_path: str) -> str:
    """The form ffmpeg gets: ``file:<abs>`` so a name can never parse as an option or protocol."""
    return f"file:{real_path}"


def under(path: str | Path, root: str | Path) -> bool:
    return _inside(os.path.realpath(path), os.path.realpath(root))
