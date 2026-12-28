"""av_veo_* tools with the HTTP layer mocked (no network, no real key)."""
from __future__ import annotations

import json

import pytest
from test_paths import call, refused

from audio_video_tools_app import credentials, jobs, netio, providers, settings, veo_jobs
from audio_video_tools_app.providers import veo

KEY = "test-key-NOT-REAL-123"
OP = "models/veo-3.1-generate-preview/operations/abc123"
URI = "https://generativelanguage.googleapis.com/v1beta/files/xyz:download?alt=media"


class FakeNet:
    def __init__(self):
        self.calls = []
        self.queue = []  # (status, dict) responses for request()
        self.video = b"\x00\x00\x00\x18ftypmp42video-bytes"
        self.download_error = None

    def request(self, method, url, headers, body=None, timeout=60):
        self.calls.append((method, url, dict(headers), json.loads(body) if body else None))
        status, doc = self.queue.pop(0)
        return status, json.dumps(doc).encode()

    def download(self, url, headers, dest, max_bytes, timeout=120):
        self.calls.append(("DOWNLOAD", url, dict(headers), None))
        if self.download_error:
            raise self.download_error
        with open(dest, "wb") as f:
            f.write(self.video)
        return len(self.video)


@pytest.fixture
def net(tmp_path, monkeypatch, ws):
    monkeypatch.setattr(jobs, "jobs_root", lambda: tmp_path / "jobs")
    monkeypatch.setattr(veo_jobs, "POLL_INTERVAL_S", 0.0)
    fake = FakeNet()
    monkeypatch.setattr(netio, "request", fake.request)
    monkeypatch.setattr(netio, "download", fake.download)
    credentials.set_reader(lambda name: KEY if name == "gemini_api_key" else None)
    yield fake
    credentials.set_reader(None)


def out(res):
    assert res["isError"] is False, res["content"][0]["text"]
    return json.loads(res["content"][0]["text"])


def done_doc(uri=URI):
    return {"name": OP, "done": True, "response": {"generateVideoResponse": {"generatedSamples": [{"video": {"uri": uri}}]}}}


def start(net, **args):
    net.queue.append((200, {"name": OP}))
    return out(call("av_veo_generate", {"prompt": "a fox", **args}))


def png(ws, name="a.png"):
    p = ws["tmp"] / name
    p.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    return str(p)


def test_no_credential_is_a_structured_error_not_a_crash(net):
    credentials.set_reader(None)
    res = call("av_veo_generate", {"prompt": "x"})
    assert refused(res, "credential_not_configured") and "gemini_api_key" in res["content"][0]["text"]
    credentials.set_reader(lambda n: (_ for _ in ()).throw(RuntimeError("store down")))
    assert refused(call("av_veo_generate", {"prompt": "x"}), "credential_not_configured")
    credentials.set_reader(lambda n: "   ")
    assert refused(call("av_veo_generate", {"prompt": "x"}), "credential_not_configured")
    assert net.calls == []


def test_generate_text_to_video_request_shape_and_key_header_only(net):
    res = start(net, aspect_ratio="9:16", duration_s=6, negative_prompt="blur")
    assert res["status"] == "running" and len(res["job_id"]) == 12 and "remote_id" not in res
    method, url, headers, body = net.calls[0]
    assert method == "POST" and url.endswith("/models/veo-3.1-generate-preview:predictLongRunning")
    assert headers["x-goog-api-key"] == KEY and KEY not in url
    assert body == {"instances": [{"prompt": "a fox"}],
                    "parameters": {"aspectRatio": "9:16", "durationSeconds": 6, "negativePrompt": "blur"}}
    assert KEY not in json.dumps(res)


def test_image_and_reference_images_are_encoded(net, ws):
    start(net, input_image=png(ws), resolution="720p")
    inst = net.calls[0][3]["instances"][0]
    assert inst["image"]["mimeType"] == "image/png" and inst["image"]["bytesBase64Encoded"]
    start(net, reference_images=[png(ws, "r1.png"), png(ws, "r2.png")])
    inst = net.calls[1][3]["instances"][0]
    assert [r["referenceType"] for r in inst["referenceImages"]] == ["asset", "asset"]
    assert net.calls[1][3]["parameters"]["durationSeconds"] == 8


@pytest.mark.parametrize("args,why", [
    ({"prompt": ""}, "prompt"), ({"prompt": "x", "aspect_ratio": "4:3"}, "aspect_ratio"),
    ({"prompt": "x", "duration_s": 5}, "duration_s"), ({"prompt": "x", "duration_s": True}, "duration_s"),
    ({"prompt": "x", "resolution": "4k"}, "resolution"), ({"prompt": "x", "negative_prompt": 3}, "negative_prompt"),
    ({"prompt": "x", "reference_images": "a"}, "reference_images"),
    ({"prompt": "x", "reference_images": ["/a"] * 4}, "reference_images"),
    ({"prompt": "x", "input_image": "/a", "reference_images": ["/b"]}, "cannot be combined"),
    ({"prompt": "x", "reference_images": ["/b"], "duration_s": 4}, "duration_s=8"),
    ({"prompt": "x", "resolution": "1080p", "duration_s": 6}, "duration_s=8"),
    ({"prompt": "x", "model": "../evil"}, "veo-"),
])
def test_bad_arguments_are_refused_before_any_request(net, args, why):
    res = call("av_veo_generate", args)
    assert res["isError"] and why in res["content"][0]["text"]
    assert net.calls == []


def test_image_inputs_are_confined_and_typed(net, ws, tmp_path):
    outside = tmp_path / "out.png"
    outside.write_bytes(b"x")
    assert refused(call("av_veo_generate", {"prompt": "x", "input_image": str(outside)}), "path_not_allowed")
    gif = ws["tmp"] / "a.gif"
    gif.write_bytes(b"GIF89a")
    assert refused(call("av_veo_generate", {"prompt": "x", "input_image": str(gif)}), "bad_argument")
    big = ws["tmp"] / "big.png"
    big.write_bytes(b"x")
    import os
    os.truncate(big, veo_jobs.MAX_IMAGE_BYTES + 1)
    assert refused(call("av_veo_generate", {"prompt": "x", "input_image": str(big)}), "bad_argument")
    assert net.calls == []


def test_status_running_then_succeeded_then_download(net, ws):
    jid = start(net)["job_id"]
    net.queue.append((200, {"name": OP, "done": False}))
    assert out(call("av_veo_status", {"job_id": jid}))["status"] == "running"
    net.queue.append((200, done_doc()))
    st = out(call("av_veo_status", {"job_id": jid}))
    assert st["status"] == "succeeded" and "av_veo_download" in st["hint"]
    assert net.calls[-1][1].endswith(f"/v1beta/{OP}")
    dest = ws["tmp"] / "v.mp4"
    res = out(call("av_veo_download", {"job_id": jid, "output": str(dest)}))
    assert res["bytes"] == len(net.video) and dest.read_bytes() == net.video
    assert net.calls[-1][2] == {"x-goog-api-key": KEY}
    again = out(call("av_veo_status", {"job_id": jid}))
    assert again["output"] == str(dest)
    assert refused(call("av_veo_download", {"job_id": jid, "output": str(dest)}), "output_exists")
    out(call("av_veo_download", {"job_id": jid, "output": str(dest), "overwrite": True}))


def test_status_wait_polls_until_done(net):
    jid = start(net)["job_id"]
    net.queue += [(200, {"done": False}), (200, done_doc())]
    assert out(call("av_veo_status", {"job_id": jid, "wait_s": 5}))["status"] == "succeeded"
    assert refused(call("av_veo_status", {"job_id": jid, "wait_s": "x"}), "bad_argument")


def test_failed_operation_and_filtered_results(net):
    jid = start(net)["job_id"]
    net.queue.append((200, {"done": True, "error": {"message": f"blocked {KEY}"}}))
    st = out(call("av_veo_status", {"job_id": jid}))
    assert st["status"] == "failed" and KEY not in st["error"]
    res = call("av_veo_download", {"job_id": jid, "output": "/x.mp4"})
    assert refused(res, "not_ready") and "blocked" in res["content"][0]["text"]
    jid2 = start(net)["job_id"]
    net.queue.append((200, {"done": True, "response": {"generateVideoResponse": {"raiMediaFilteredReasons": ["celebrity"]}}}))
    assert "celebrity" in out(call("av_veo_status", {"job_id": jid2}))["error"]


def test_download_not_ready_and_bad_extension(net, ws):
    jid = start(net)["job_id"]
    net.queue.append((200, {"done": False}))
    res = call("av_veo_download", {"job_id": jid, "output": str(ws["tmp"] / "v.mp4")})
    assert refused(res, "not_ready") and "av_veo_status" in res["content"][0]["text"]
    net.queue.append((200, done_doc()))
    assert refused(call("av_veo_download", {"job_id": jid, "output": str(ws["tmp"] / "v.webm")}), "format_not_allowed")
    net.queue.append((200, done_doc()))
    assert refused(call("av_veo_download", {"job_id": jid, "output": str(ws["ro"] / "v.mp4")}), "path_read_only")


def test_download_failure_leaves_no_partial_file(net, ws):
    jid = start(net)["job_id"]
    net.queue.append((200, done_doc()))
    net.download_error = netio.NetError(f"boom {KEY}")
    res = call("av_veo_download", {"job_id": jid, "output": str(ws["tmp"] / "v.mp4")})
    assert refused(res, "network_error") and KEY not in res["content"][0]["text"]
    assert list(ws["tmp"].iterdir()) == []


def test_unknown_and_malformed_job_ids(net):
    assert refused(call("av_veo_status", {"job_id": "nope"}), "job_not_found")
    assert refused(call("av_veo_status", {}), "job_not_found")
    assert refused(call("av_veo_download", {"job_id": "0" * 12, "output": "/x.mp4"}), "job_not_found")
    (veo_jobs.veo_root() / ("a" * 12)).mkdir(parents=True)
    assert refused(call("av_veo_status", {"job_id": "a" * 12}), "job_not_found")


def test_status_of_finished_job_needs_no_credential(net):
    jid = start(net)["job_id"]
    net.queue.append((200, done_doc()))
    out(call("av_veo_status", {"job_id": jid}))
    credentials.set_reader(None)
    assert out(call("av_veo_status", {"job_id": jid}))["status"] == "succeeded"


@pytest.mark.parametrize("status,code", [(401, "credential_rejected"), (403, "credential_rejected"),
                                         (429, "rate_limited"), (500, "api_error"), (400, "api_error")])
def test_http_errors_map_to_codes_and_redact_the_key(net, status, code):
    net.queue.append((status, {"error": {"message": f"nope {KEY}"}}))
    res = call("av_veo_generate", {"prompt": "x"})
    text = res["content"][0]["text"]
    assert refused(res, code) and KEY not in text and f"HTTP {status}" in text


def test_non_json_error_body_and_network_error_and_bad_operation(net, monkeypatch):
    monkeypatch.setattr(netio, "request", lambda *a, **k: (502, b"<html>"))
    assert "HTTP 502" in call("av_veo_generate", {"prompt": "x"})["content"][0]["text"]

    def boom(*a, **k):
        raise netio.NetError("network error: URLError")
    monkeypatch.setattr(netio, "request", boom)
    assert refused(call("av_veo_generate", {"prompt": "x"}), "network_error")
    monkeypatch.setattr(netio, "request", lambda *a, **k: (200, b"[]"))
    assert refused(call("av_veo_generate", {"prompt": "x"}), "api_error")
    monkeypatch.setattr(netio, "request", lambda *a, **k: (200, json.dumps({"name": "../x"}).encode()))
    assert refused(call("av_veo_generate", {"prompt": "x"}), "api_error")


def test_key_is_never_sent_to_a_non_google_uri(net, ws):
    jid = start(net)["job_id"]
    net.queue.append((200, done_doc("https://evil.example.com/v.mp4")))
    res = call("av_veo_download", {"job_id": jid, "output": str(ws["tmp"] / "v.mp4")})
    assert refused(res, "api_error") and not any(c[0] == "DOWNLOAD" for c in net.calls)
    assert refused(call("av_veo_download", {"job_id": jid, "output": str(ws["tmp"] / "w.mp4")}), "api_error")


def test_corrupt_stored_operation_name_is_refused(net):
    jid = start(net)["job_id"]
    p = veo_jobs.veo_root() / jid / "job.json"
    spec = json.loads(p.read_text())
    spec["remote_id"] = "../../etc"
    p.write_text(json.dumps(spec))
    assert refused(call("av_veo_status", {"job_id": jid}), "api_error")


def test_prune_removes_old_jobs(net):
    jid = start(net)["job_id"]
    import os
    import time
    old = time.time() - veo_jobs.RETENTION_S - 10
    os.utime(veo_jobs.veo_root() / jid, (old, old))
    (veo_jobs.veo_root() / "stray.txt").write_text("x")
    start(net)
    assert not (veo_jobs.veo_root() / jid).exists()


def test_provider_registry_hook():
    assert providers.names() == ["veo"] and providers.get("veo").name == "veo"
    with pytest.raises(providers.ProviderError):
        providers.get("replicate")

    class Fake:
        name = "fake"
    providers.register(Fake())
    try:
        assert providers.get("fake").name == "fake"
    finally:
        providers._REGISTRY.pop("fake")


def test_poll_unknown_job_provider_is_an_error(net):
    jid = start(net)["job_id"]
    p = veo_jobs.veo_root() / jid / "job.json"
    spec = json.loads(p.read_text())
    spec["provider"] = "gone"
    p.write_text(json.dumps(spec))
    assert refused(call("av_veo_status", {"job_id": jid}), "unknown_provider")


def test_settings_veo_fields():
    d = settings.resolve({})
    assert d["veo_model"] == "veo-3.1-generate-preview" and d["gemini_api_key_secret"] == "gemini_api_key"
    r = settings.resolve({"veo_model": "veo-9", "gemini_api_key_secret": "bad name!"})
    assert r["veo_model"] == "veo-9" and r["gemini_api_key_secret"] == "gemini_api_key"


def test_configured_model_is_used(net):
    from audio_video_tools_app.mcp import tools
    tools.set_config_resolver(lambda: {"veo_model": "veo-3.1-fast-generate-preview"})
    try:
        start(net)
    finally:
        tools.set_config_resolver(lambda: {})
    assert "veo-3.1-fast-generate-preview:predictLongRunning" in net.calls[0][1]


def test_fetch_wraps_redirect_and_size_errors_and_encode():
    p = veo.VeoProvider()
    assert p.encode_image(b"ab", "image/png") == {"b64": "YWI=", "mime": "image/png"}
    with pytest.raises(providers.ProviderError):
        p.fetch({}, KEY, "/x")
