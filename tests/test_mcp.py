"""MCP protocol + the real-ffmpeg probe tests (run the pinned binary installed by scripts/install_ffmpeg.sh)."""
from __future__ import annotations

import asyncio
import json
import os

import pytest
from conftest import make_media
from test_paths import call, refused

from audio_video_tools_app import ffmpeg, mcp_config, settings
from audio_video_tools_app.mcp import self_register, tools
from audio_video_tools_app.mcp.http_handler import handle_request


def rpc(method, params=None):
    return asyncio.run(handle_request({"jsonrpc": "2.0", "id": 7, "method": method, "params": params or {}}))


def test_initialize_and_tools_list():
    init = rpc("initialize")["result"]
    assert init["serverInfo"]["name"] == "audio-video-tools"
    assert rpc("notifications/initialized") is None
    listed = rpc("tools/list")["result"]["tools"]
    assert [t["name"] for t in listed] [:2] == ["av_info", "av_probe"] and len(listed) == 12
    assert all(t["name"].startswith("av_") and t["inputSchema"]["type"] == "object" for t in listed)
    assert rpc("nope")["error"]["code"] == -32601


def test_unknown_tool_and_crash_are_tool_errors(monkeypatch):
    assert rpc("tools/call", {"name": "av_nope"})["result"]["isError"] is True
    monkeypatch.setitem(tools.HANDLERS, "av_info", lambda a: 1 / 0)
    res = rpc("tools/call", {"name": "av_info"})["result"]
    assert res["isError"] is True and "av_info failed" in res["content"][0]["text"]


def test_info_lists_roots_and_limits(ws):
    info = json.loads(call("av_info", {})["content"][0]["text"])
    assert info["ffmpeg"].startswith("ffmpeg version 7.")
    assert os.path.realpath(ws["tmp"]) in info["write_roots"]
    assert os.path.realpath(ws["ro"]) not in info["write_roots"]
    assert info["limits"] == settings.DEFAULTS


def test_limits_follow_config_resolver_and_survive_a_broken_one():
    tools.set_config_resolver(lambda: {"threads": 4, "nice": "x", "max_frames": True, "job_timeout_s": 5})
    try:
        lim = tools.limits()
        assert lim["threads"] == 4 and lim["nice"] == 10 and lim["max_frames"] == 2000
        assert lim["job_timeout_s"] == 10  # clamped to the minimum
        tools.set_config_resolver(lambda: 1 / 0)
        assert tools.limits() == settings.DEFAULTS
    finally:
        tools.set_config_resolver(lambda: {})


def test_probe_returns_ffprobe_json(ws, clip):
    out = json.loads(call("av_probe", {"path": str(clip)})["content"][0]["text"])
    kinds = sorted(s["codec_type"] for s in out["ffprobe"]["streams"])
    assert kinds == ["audio", "video"]
    video = next(s for s in out["ffprobe"]["streams"] if s["codec_type"] == "video")
    assert (video["width"], video["height"]) == (64, 64)
    assert "video h264 64x64" in out["summary"] and "audio aac" in out["summary"]


def test_probe_image_and_audio_only(ws):
    audio = make_media(ws["tmp"] / "a.m4a", video=False)
    assert json.loads(call("av_probe", {"path": str(audio)})["content"][0]["text"])["ffprobe"]["streams"][0]["codec_type"] == "audio"


def test_hls_playlist_disguised_as_mp4_is_refused(ws):
    """-format_whitelist proof: a playlist named x.mp4 that points at /etc/passwd is not demuxed."""
    evil = ws["tmp"] / "x.mp4"
    evil.write_text("#EXTM3U\n#EXT-X-VERSION:3\n#EXTINF:1.0,\nfile:///etc/passwd\n#EXT-X-ENDLIST\n")
    result = call("av_probe", {"path": str(evil)})
    assert refused(result, "format_not_allowed")
    assert "root:" not in result["content"][0]["text"]


def test_valid_media_in_a_container_off_the_whitelist_is_refused(ws, clip):
    """The whitelist itself holds: a genuine NUT stream is readable by ffmpeg but not allowed."""
    import subprocess

    ts = ws["tmp"] / "sneaky.mp4"
    subprocess.run([ffmpeg.binary("ffmpeg"), "-y", "-loglevel", "error", "-i", str(clip), "-c", "copy",
                    "-f", "nut", str(ts)], check=True, timeout=60)
    assert subprocess.run([ffmpeg.binary("ffprobe"), "-v", "error", "-protocol_whitelist", "file",
                           "-format_whitelist", "nut", f"file:{ts}"], check=False).returncode == 0
    assert refused(call("av_probe", {"path": str(ts)}), "format_not_allowed")


def test_probe_timeout_is_a_tool_error(ws, clip, monkeypatch):
    import subprocess

    def slow(*a, **k):
        raise subprocess.TimeoutExpired("ffprobe", 30)

    monkeypatch.setattr(ffmpeg.subprocess, "run", slow)
    result = call("av_probe", {"path": str(clip)})
    assert result["isError"] and "timed out" in result["content"][0]["text"]


def test_missing_binary_is_a_readable_error(ws, clip, monkeypatch):
    monkeypatch.setenv("AW_WORKSPACE_HOME", str(ws["base"] / "nohome"))
    result = call("av_probe", {"path": str(clip)})
    assert result["isError"] and "is not installed" in result["content"][0]["text"]


def test_summarize_edge_cases():
    assert ffmpeg.summarize({"format": {"format_name": "x"}, "streams": []}) == "x"
    doc = {"format": {"format_name": "x"}, "streams": [{"codec_type": "subtitle"}]}
    assert ffmpeg.summarize(doc) == "x | subtitle"


def test_self_register_entry(monkeypatch):
    monkeypatch.setenv("AW_WORKSPACE_API_KEY", "k")
    entry = self_register.build_self_entry(9031)
    assert entry["url"].endswith(":9031/api/apps/audio-video-tools/mcp")
    assert entry["headers"] == {"X-Api-Key": "k"}
    monkeypatch.delenv("AW_WORKSPACE_API_KEY")
    assert "headers" not in self_register.build_self_entry()


def test_write_mcp_json_is_idempotent(tmp_path):
    doc = mcp_config.write_mcp_json(str(tmp_path), 9030)
    assert list(doc["mcpServers"]) == ["audio-video-tools"]
    mtime = (tmp_path / "mcp.json").stat().st_mtime_ns
    mcp_config.write_mcp_json(str(tmp_path), 9030)
    assert (tmp_path / "mcp.json").stat().st_mtime_ns == mtime


def test_settings_resolve_defaults():
    assert settings.resolve(None) == settings.DEFAULTS
    pytest.importorskip("jsonschema")
