"""Provider credentials, read at call time from the workspace secret store (``ctx.secrets``).

The key is never cached, logged, returned or written. ``set_reader`` is wired by the plugin;
without a reader (standalone, tests) every lookup is "not configured".
"""
from __future__ import annotations

from collections.abc import Callable

_reader: Callable[[str], str | None] | None = None


class CredentialError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code


def set_reader(reader: Callable[[str], str | None] | None) -> None:
    global _reader
    _reader = reader


def api_key(secret_name: str, provider: str) -> str:
    value = None
    if _reader is not None:
        try:
            value = _reader(secret_name)
        except Exception:  # noqa: BLE001 - a broken store must read as "not configured"
            value = None
    if not isinstance(value, str) or not value.strip():
        raise CredentialError(
            "credential_not_configured",
            f"no {provider} API key. Store one in this app's secret store under the name "
            f"{secret_name!r} (app config field gemini_api_key) and retry.")
    return value.strip()
