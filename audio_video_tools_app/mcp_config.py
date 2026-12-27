"""Builds this app's root ``mcp.json`` (read by aw-mcp-gateway's app-scan).

``contributes.mcp.provides`` in aw-app.json registers **nothing**: an app that declares only
that installs clean and serves zero tools. The write is skipped when nothing changed, because
the gateway reloads on mtime and each reload briefly drops every tool it proxies.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from .mcp import self_register

SERVER_NAME = self_register.MCP_SERVER_NAME


def build_mcp_servers(port: int | None = None) -> dict:
    return {SERVER_NAME: self_register.build_self_entry(port)}


def write_mcp_json(package_dir: str, port: int | None = None) -> dict:
    doc = {"mcpServers": build_mcp_servers(port or int(os.environ.get("AW_PORT") or 9030))}
    body = json.dumps(doc, indent=2) + "\n"
    path = Path(package_dir) / "mcp.json"
    try:
        if path.read_text(encoding="utf-8") == body:
            return doc
    except FileNotFoundError:
        pass
    path.write_text(body, encoding="utf-8")
    return doc
