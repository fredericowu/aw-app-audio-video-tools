"""Generation providers behind the av_veo_* tools.

A provider turns a validated request into a remote job and later into a downloadable video:

* ``submit(req, key) -> remote_id``
* ``poll(remote_id, key) -> {"state": "running"|"succeeded"|"failed", "error"?, "result"?}``
* ``fetch(result, key, dest, max_bytes) -> bytes_written``

Veo (Gemini API) is the first; another one (for example cloud matting) registers itself with
``register`` and is addressed through the stored ``provider`` name, with no change to the tools.
"""
from __future__ import annotations


class ProviderError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code


_REGISTRY: dict[str, object] = {}


def register(provider) -> None:
    _REGISTRY[provider.name] = provider


def get(name: str):
    try:
        return _REGISTRY[name]
    except KeyError:
        raise ProviderError("unknown_provider", f"no provider {name!r}") from None


def names() -> list[str]:
    return sorted(_REGISTRY)


from . import veo  # noqa: E402,F401  registers itself
