"""Entrypoint (``aw-app.json`` runtime.entrypoint): installs the bundled ffmpeg through the gated
``ctx.commands`` facade, mounts the routes and writes this app's ``mcp.json``."""
from __future__ import annotations

import json
import logging
import os

from . import credentials, mcp_config, routes as routes_mod, settings
from .mcp import tools

log = logging.getLogger("aw_apps.audio-video-tools")


class AudioVideoToolsPlugin:
    async def activate(self, ctx) -> None:
        self.ctx = ctx
        with open(os.path.join(ctx.package_dir, "aw-app.json"), encoding="utf-8") as f:
            manifest = json.load(f)

        # the x-secret config field lands in ctx.secrets or ctx.config depending on the host version
        def _read_secret(name: str):
            try:
                value = ctx.secrets.read(name)
            except Exception:  # noqa: BLE001 - a missing key may raise; fall back to config
                value = None
            return value or (ctx.config or {}).get(name)

        credentials.set_reader(_read_secret)
        tools.set_config_resolver(lambda: settings.resolve(dict(ctx.config or {})))
        for cli in manifest.get("contributes", {}).get("system_clis", []):
            ctx.commands.install_system_cli(cli["name"], cli["installer"],
                                            uninstall="scripts/uninstall.sh", verify=cli.get("verify"))
        ctx.routes.register(routes_mod.build_routes(ctx))
        port = int(os.environ.get("AW_PORT") or 9030)
        doc = mcp_config.write_mcp_json(ctx.package_dir, port)
        log.info("audio-video-tools activated: mcp=%s", sorted(doc["mcpServers"]))

    async def deactivate(self) -> None:
        log.info("audio-video-tools deactivated")
