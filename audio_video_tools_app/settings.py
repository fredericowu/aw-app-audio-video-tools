"""Config knobs (aw-app.json config_schema) with their defaults and clamps."""
from __future__ import annotations

import re

DEFAULTS = {
    "max_concurrent_jobs": 2,
    "job_timeout_s": 1800,
    "threads": 2,
    "nice": 10,
    "min_free_disk_mb": 1024,
    "max_frames": 2000,
    "veo_model": "veo-3.1-generate-preview",
    "gemini_api_key_secret": "gemini_api_key",
}
BOUNDS = {
    "max_concurrent_jobs": (1, 8),
    "job_timeout_s": (10, 21600),
    "threads": (1, 16),
    "nice": (0, 19),
    "min_free_disk_mb": (0, 1_000_000),
    "max_frames": (1, 20000),
}


STR_KEYS = ("veo_model", "gemini_api_key_secret")
_STR_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def resolve(config: dict | None) -> dict:
    """Defaults overlaid with the app config; bad or out-of-range values fall back or clamp."""
    out = dict(DEFAULTS)
    for key, (lo, hi) in BOUNDS.items():
        raw = (config or {}).get(key)
        if raw is None or isinstance(raw, bool):
            continue
        try:
            value = int(raw)
        except (TypeError, ValueError):
            continue
        out[key] = max(lo, min(hi, value))
    for key in STR_KEYS:
        raw = (config or {}).get(key)
        if isinstance(raw, str) and _STR_RE.match(raw.strip()):
            out[key] = raw.strip()
    return out
