"""Plugin wiring (ctx facades) and the backend sub-app (doctor, mcp transport)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from audio_video_tools_app import ffmpeg, plugin, routes

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = json.loads((ROOT / "aw-app.json").read_text())


def _ctx(tmp_path):
    ctx = MagicMock()
    ctx.package_dir = str(tmp_path)
    ctx.config = {"threads": 3}
    (tmp_path / "aw-app.json").write_text(json.dumps(MANIFEST))
    return ctx


def test_activate_installs_clis_mounts_routes_and_writes_mcp_json(tmp_path):
    ctx = _ctx(tmp_path)
    asyncio.run(plugin.AudioVideoToolsPlugin().activate(ctx))
    clis = MANIFEST["contributes"]["system_clis"]
    assert [c.args[0] for c in ctx.commands.install_system_cli.call_args_list] == [c["name"] for c in clis]
    for call, cli in zip(ctx.commands.install_system_cli.call_args_list, clis):
        assert call.args[1] == cli["installer"]
        assert call.kwargs == {"uninstall": "scripts/uninstall.sh", "verify": cli["verify"]}
    ctx.routes.register.assert_called_once()
    assert "audio-video-tools" in json.loads((tmp_path / "mcp.json").read_text())["mcpServers"]
    asyncio.run(plugin.AudioVideoToolsPlugin().deactivate())


def test_manifest_declares_both_clis_and_the_doctor_check():
    assert [c["name"] for c in MANIFEST["contributes"]["system_clis"]] == ["aw-ffmpeg", "aw-ffprobe"]
    assert MANIFEST["contributes"]["doctor"] == [{"label": "ffmpeg", "route": "/doctor/ffmpeg"}]
    assert MANIFEST["id"] == "audio-video-tools" and MANIFEST["id"] != "aw-app-template"
    assert set(MANIFEST["permissions"]) == {"routes:register", "commands:install", "fs:workspace-data", "net:outbound", "agents:contribute", "secrets:own"}


def test_routes_doctor_and_mcp_transport(ws, monkeypatch):
    client = TestClient(routes.build_routes())
    doc = client.get("/doctor/ffmpeg").json()
    assert doc["ok"] is True and "ffmpeg version 7." in doc["detail"]
    assert client.get("/mcp.json").json()["mcpServers"]["audio-video-tools"]["type"] == "http"
    assert client.get("/mcp").status_code == 405
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    assert len(client.post("/mcp", json=body).json()["result"]["tools"]) == 18
    assert len(client.post("/mcp", json=[body, body]).json()) == 2
    assert client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code == 202


def test_doctor_reports_missing_ffmpeg(ws, monkeypatch):
    monkeypatch.setenv("AW_WORKSPACE_HOME", str(ws["base"] / "nohome"))
    doc = TestClient(routes.build_routes()).get("/doctor/ffmpeg").json()
    assert doc["ok"] is False and "not installed" in doc["detail"]


def test_doctor_reports_silent_ffmpeg(ws, monkeypatch):
    monkeypatch.setattr(ffmpeg, "version", lambda: "")
    assert TestClient(routes.build_routes()).get("/doctor/ffmpeg").json()["ok"] is False


def test_credential_reader_falls_back_to_config_when_secret_read_raises(tmp_path):
    from audio_video_tools_app import credentials
    ctx = _ctx(tmp_path)
    ctx.config = {"gemini_api_key": "cfg-key"}
    ctx.secrets.read.side_effect = KeyError("gemini_api_key")
    asyncio.run(plugin.AudioVideoToolsPlugin().activate(ctx))
    try:
        assert credentials.api_key("gemini_api_key", "Gemini") == "cfg-key"
        ctx.secrets.read.side_effect = None
        ctx.secrets.read.return_value = "secret-key"
        assert credentials.api_key("gemini_api_key", "Gemini") == "secret-key"
    finally:
        credentials.set_reader(None)
