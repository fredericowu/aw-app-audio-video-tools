"""The only HTTP layer. Tests replace ``request`` and ``download``; nothing else touches the network.

The API key travels in a header and only to hosts under ``googleapis.com``. Redirects are followed
by hand so the header is never forwarded to another host.
"""
from __future__ import annotations

import os
import urllib.error
import urllib.parse
import urllib.request

KEY_HOST_SUFFIX = ".googleapis.com"
MAX_REDIRECTS = 5


class NetError(Exception):
    """Transport failure (DNS, TLS, timeout, refused redirect). Never carries request headers."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # noqa: D102
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def _check_url(url: str) -> urllib.parse.SplitResult:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise NetError("only https URLs are allowed")
    return parts


def _send(method: str, url: str, headers: dict, body: bytes | None, timeout: float):
    """One request, no redirect following. Returns the open response (also for 3xx/4xx/5xx)."""
    parts = _check_url(url)
    hdrs = dict(headers)
    if not (parts.hostname or "").endswith(KEY_HOST_SUFFIX):
        hdrs = {k: v for k, v in hdrs.items() if k.lower() != "x-goog-api-key"}
    req = urllib.request.Request(url, data=body, method=method, headers=hdrs)
    try:
        return _opener.open(req, timeout=timeout)
    except urllib.error.HTTPError as exc:
        return exc
    except (urllib.error.URLError, OSError) as exc:
        raise NetError(f"network error: {type(exc).__name__}") from exc


def request(method: str, url: str, headers: dict, body: bytes | None = None,
            timeout: float = 60) -> tuple[int, bytes]:
    """(status, body bytes); 4xx/5xx are returned, not raised."""
    resp = _send(method, url, headers, body, timeout)
    try:
        return resp.status, resp.read(8 * 1024 * 1024)
    finally:
        resp.close()


def download(url: str, headers: dict, dest: str, max_bytes: int, timeout: float = 120) -> int:
    """Stream ``url`` to ``dest`` (following redirects by hand); returns bytes written."""
    for _ in range(MAX_REDIRECTS + 1):
        resp = _send("GET", url, headers, None, timeout)
        status = resp.status
        if status in (301, 302, 303, 307, 308):
            location = resp.headers.get("Location")
            resp.close()
            if not location:
                raise NetError("redirect without a Location")
            url = urllib.parse.urljoin(url, location)
            continue
        break
    else:
        raise NetError("too many redirects")
    try:
        if status != 200:
            raise NetError(f"download failed with HTTP {status}")
        written = 0
        with open(dest, "wb") as out:
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                written += len(chunk)
                if written > max_bytes:
                    raise NetError(f"video larger than {max_bytes} bytes")
                out.write(chunk)
        return written
    except BaseException:
        try:
            os.unlink(dest)
        except OSError:
            pass
        raise
    finally:
        resp.close()
