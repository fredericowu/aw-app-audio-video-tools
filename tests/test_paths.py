"""The path guarantee (PO done-when f): every refusal, at the resolver and through the MCP handler."""
from __future__ import annotations

import asyncio
import json
import os

import pytest

from audio_video_tools_app import paths
from audio_video_tools_app.mcp.http_handler import handle_request


def call(name: str, args: dict) -> dict:
    req = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}
    return asyncio.run(handle_request(req))["result"]


def refused(result: dict, code: str) -> bool:
    return result["isError"] is True and result["content"][0]["text"].startswith(code + ":")


def test_roots_are_tmp_plus_mapped_folders(ws):
    rs = paths.roots()
    assert rs["read"] == [os.path.realpath(ws["tmp"]), os.path.realpath(ws["rw"]), os.path.realpath(ws["ro"])]
    assert rs["write"] == [os.path.realpath(ws["tmp"]), os.path.realpath(ws["rw"])]


@pytest.mark.parametrize("bad", [
    "/etc/passwd",
    "/opt/aw-workspace/.tmp/../.env",
    "../x.mp4",
    "x.mp4",
    "/tmp/x.mp4",
    "",
    None,
    "a\x00b.mp4",
])
def test_resolve_input_refuses_outside_or_relative(ws, bad):
    with pytest.raises(paths.PathError) as err:
        paths.resolve_input(bad)
    assert err.value.code == "path_not_allowed"


def test_dotdot_that_climbs_out_of_tmp_is_refused(ws):
    sneaky = os.path.join(str(ws["tmp"]), "..", "secret.mp4")
    (ws["base"] / "secret.mp4").write_bytes(b"x")
    with pytest.raises(paths.PathError) as err:
        paths.resolve_input(sneaky)
    assert err.value.code == "path_not_allowed"


def test_symlink_escape_is_refused(ws):
    os.symlink("/etc", ws["tmp"] / "link")
    with pytest.raises(paths.PathError) as err:
        paths.resolve_input(str(ws["tmp"] / "link" / "passwd"))
    assert err.value.code == "path_not_allowed"


def test_sibling_prefix_is_not_inside(ws):
    evil = ws["base"] / ".tmp-evil"
    evil.mkdir()
    (evil / "x.mp4").write_bytes(b"x")
    with pytest.raises(paths.PathError) as err:
        paths.resolve_input(str(evil / "x.mp4"))
    assert err.value.code == "path_not_allowed"


def test_input_must_exist_and_be_a_file(ws):
    with pytest.raises(paths.PathError) as err:
        paths.resolve_input(str(ws["tmp"] / "missing.mp4"))
    assert err.value.code == "input_not_found"
    with pytest.raises(paths.PathError) as err:
        paths.resolve_input(str(ws["tmp"]))
    assert err.value.code == "input_not_found"


def test_input_in_mapped_folder_ro_is_allowed_to_read(ws):
    f = ws["ro"] / "a.mp4"
    f.write_bytes(b"x")
    assert paths.resolve_input(str(f)) == os.path.realpath(f)


def test_resolve_output_rules(ws):
    out = paths.resolve_output(str(ws["tmp"] / "sub" / "o.mp4"))
    assert out == os.path.join(os.path.realpath(ws["tmp"]), "sub", "o.mp4")
    assert (ws["tmp"] / "sub").is_dir()
    assert paths.resolve_output(str(ws["rw"] / "o.mp4"))
    with pytest.raises(paths.PathError) as err:
        paths.resolve_output(str(ws["ro"] / "o.mp4"))
    assert err.value.code == "path_read_only"
    with pytest.raises(paths.PathError) as err:
        paths.resolve_output("/tmp/o.mp4")
    assert err.value.code == "path_not_allowed"
    with pytest.raises(paths.PathError) as err:
        paths.resolve_output(str(ws["tmp"] / "o.exe"))
    assert err.value.code == "format_not_allowed"
    with pytest.raises(paths.PathError) as err:
        paths.resolve_output(str(ws["tmp"] / "-y.mp4"))
    assert err.value.code == "path_not_allowed"


def test_existing_output_needs_overwrite(ws):
    f = ws["tmp"] / "o.mp4"
    f.write_bytes(b"x")
    with pytest.raises(paths.PathError) as err:
        paths.resolve_output(str(f))
    assert err.value.code == "output_exists"
    assert paths.resolve_output(str(f), overwrite=True).endswith("o.mp4")
    (ws["tmp"] / "d.mp4").mkdir()
    with pytest.raises(paths.PathError) as err:
        paths.resolve_output(str(ws["tmp"] / "d.mp4"), overwrite=True)
    assert err.value.code == "output_exists"


def test_dirs(ws):
    d = paths.resolve_output_dir(str(ws["tmp"] / "frames"))
    assert os.path.isdir(d)
    assert paths.resolve_input_dir(d) == d
    with pytest.raises(paths.PathError):
        paths.resolve_output_dir("/etc/x")
    with pytest.raises(paths.PathError) as err:
        paths.resolve_output_dir(str(ws["ro"] / "f"))
    assert err.value.code == "path_read_only"
    with pytest.raises(paths.PathError) as err:
        paths.resolve_input_dir("/etc")
    assert err.value.code == "path_not_allowed"
    with pytest.raises(paths.PathError) as err:
        paths.resolve_input_dir(str(ws["tmp"] / "nope"))
    assert err.value.code == "input_not_found"


def test_as_input_arg_and_under(ws):
    assert paths.as_input_arg("/a/b") == "file:/a/b"
    assert paths.under(ws["tmp"] / "x", ws["tmp"])
    assert not paths.under("/etc", ws["tmp"])


def test_folder_source_failure_falls_back_to_tmp_only(ws):
    def boom():
        raise RuntimeError("no db")

    paths.set_folders_source(boom)
    assert paths.roots()["read"] == [os.path.realpath(ws["tmp"])]


def test_default_folder_source_without_core_is_tmp_only(ws):
    paths.set_folders_source(None)
    assert paths.roots()["read"] == [os.path.realpath(ws["tmp"])]


# ---- through the MCP handler (tools/call), not only the resolver -------------------------

@pytest.mark.parametrize("bad", ["/etc/passwd", "/opt/aw-workspace/.tmp/../.env", "../x.mp4"])
def test_mcp_probe_refuses_paths(ws, bad):
    assert refused(call("av_probe", {"path": bad}), "path_not_allowed")


def test_mcp_probe_refuses_symlink_escape_and_sibling(ws):
    os.symlink("/etc", ws["tmp"] / "link")
    assert refused(call("av_probe", {"path": str(ws["tmp"] / "link" / "passwd")}), "path_not_allowed")
    evil = ws["base"] / ".tmp-evil"
    evil.mkdir()
    (evil / "x.mp4").write_bytes(b"x")
    assert refused(call("av_probe", {"path": str(evil / "x.mp4")}), "path_not_allowed")


@pytest.mark.parametrize("weird", ["-y.mp4", "concat:a|b", "http://example.com/a.mp4", "pipe:0"])
def test_mcp_probe_refuses_option_and_protocol_looking_inputs(ws, weird):
    result = call("av_probe", {"path": weird})
    assert result["isError"] is True
    assert result["content"][0]["text"].startswith("path_not_allowed:")


def test_mcp_probe_option_looking_file_inside_tmp_is_a_plain_file(ws):
    """A real file named -y.mp4 is still passed as file:<abs>, never parsed as an option."""
    (ws["tmp"] / "-y.mp4").write_bytes(b"not media")
    result = call("av_probe", {"path": str(ws["tmp"] / "-y.mp4")})
    assert refused(result, "format_not_allowed")


def test_error_text_is_json_free_plain_text(ws):
    text = call("av_probe", {"path": "/etc/passwd"})["content"][0]["text"]
    assert "outside the allowed roots" in text
    with pytest.raises(json.JSONDecodeError):
        json.loads(text)
