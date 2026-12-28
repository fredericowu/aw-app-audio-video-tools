"""netio against a local plain-HTTP-free fake: URL policy and redirect/key handling (no network)."""
from __future__ import annotations

import io

import pytest

from audio_video_tools_app import netio


class Resp:
    def __init__(self, status=200, body=b"", headers=None):
        self.status, self._b, self.headers = status, io.BytesIO(body), headers or {}
        self.closed = False

    def read(self, n=-1):
        return self._b.read(n)

    def close(self):
        self.closed = True


def test_only_https_and_key_stripped_for_other_hosts(monkeypatch):
    with pytest.raises(netio.NetError):
        netio.request("GET", "http://generativelanguage.googleapis.com/x", {})
    seen = []

    class Opener:
        def open(self, req, timeout=None):
            seen.append(dict(req.header_items()))
            return Resp(200, b"{}")
    monkeypatch.setattr(netio, "_opener", Opener())
    assert netio.request("GET", "https://example.com/x", {"x-goog-api-key": "k", "A": "b"}) == (200, b"{}")
    assert "X-goog-api-key" not in seen[0] and seen[0]["A"] == "b"
    netio.request("GET", "https://generativelanguage.googleapis.com/x", {"x-goog-api-key": "k"})
    assert seen[1]["X-goog-api-key"] == "k"


def test_transport_errors_become_neterror(monkeypatch):
    import urllib.error

    class Opener:
        def __init__(self, exc):
            self.exc = exc

        def open(self, req, timeout=None):
            raise self.exc
    monkeypatch.setattr(netio, "_opener", Opener(urllib.error.URLError("dns")))
    with pytest.raises(netio.NetError):
        netio.request("GET", "https://example.com/", {})
    err = urllib.error.HTTPError("https://example.com/", 404, "nf", {}, io.BytesIO(b"{}"))
    monkeypatch.setattr(netio, "_opener", Opener(err))
    assert netio.request("GET", "https://example.com/", {})[0] == 404


def test_download_follows_redirects_without_leaking_key(monkeypatch, tmp_path):
    hops = []

    def fake_send(method, url, headers, body, timeout):
        hops.append((url, dict(headers)))
        if len(hops) == 1:
            return Resp(302, headers={"Location": "https://cdn.example.com/v"})
        return Resp(200, b"abc")
    monkeypatch.setattr(netio, "_send", fake_send)
    dest = tmp_path / "v"
    assert netio.download("https://generativelanguage.googleapis.com/f", {"x-goog-api-key": "k"}, str(dest), 10) == 3
    assert dest.read_bytes() == b"abc" and hops[1][0] == "https://cdn.example.com/v"


def test_download_failures_remove_the_file(monkeypatch, tmp_path):
    dest = tmp_path / "v"
    monkeypatch.setattr(netio, "_send", lambda *a: Resp(200, b"abcdef"))
    with pytest.raises(netio.NetError):
        netio.download("https://x.googleapis.com/f", {}, str(dest), 3)
    assert not dest.exists()
    monkeypatch.setattr(netio, "_send", lambda *a: Resp(404))
    with pytest.raises(netio.NetError):
        netio.download("https://x.googleapis.com/f", {}, str(dest), 3)
    monkeypatch.setattr(netio, "_send", lambda *a: Resp(302, headers={}))
    with pytest.raises(netio.NetError):
        netio.download("https://x.googleapis.com/f", {}, str(dest), 3)
    monkeypatch.setattr(netio, "_send", lambda *a: Resp(302, headers={"Location": "/again"}))
    with pytest.raises(netio.NetError):
        netio.download("https://x.googleapis.com/f", {}, str(dest), 3)


def test_no_redirect_handler_declines():
    assert netio._NoRedirect().redirect_request() is None
