"""Veo through the Gemini API (generativelanguage.googleapis.com, long-running operation)."""
from __future__ import annotations

import base64
import json
import re
import urllib.parse

from .. import netio
from . import ProviderError, register

BASE = "https://generativelanguage.googleapis.com/v1beta"
OP_RE = re.compile(r"^[A-Za-z0-9_./-]{3,200}$")
MODEL_RE = re.compile(r"^veo-[a-z0-9.\-]{1,60}$")
MAX_VIDEO_BYTES = 1024 * 1024 * 1024


def _redact(text: str, key: str) -> str:
    return text.replace(key, "***") if key else text


class VeoProvider:
    name = "veo"

    @staticmethod
    def body(req: dict) -> dict:
        """The predictLongRunning JSON for a validated request (images already base64)."""
        instance: dict = {"prompt": req["prompt"]}
        if req.get("image"):
            instance["image"] = {"bytesBase64Encoded": req["image"]["b64"], "mimeType": req["image"]["mime"]}
        if req.get("reference_images"):
            instance["referenceImages"] = [
                {"image": {"bytesBase64Encoded": r["b64"], "mimeType": r["mime"]}, "referenceType": "asset"}
                for r in req["reference_images"]]
        params = {"aspectRatio": req["aspect_ratio"], "durationSeconds": req["duration_s"]}
        if req.get("resolution"):
            params["resolution"] = req["resolution"]
        if req.get("negative_prompt"):
            params["negativePrompt"] = req["negative_prompt"]
        return {"instances": [instance], "parameters": params}

    def _call(self, method: str, url: str, key: str, body: dict | None = None) -> dict:
        data = json.dumps(body).encode() if body is not None else None
        headers = {"x-goog-api-key": key, "Content-Type": "application/json"}
        try:
            status, raw = netio.request(method, url, headers, data)
        except netio.NetError as exc:
            raise ProviderError("network_error", _redact(str(exc), key)) from exc
        try:
            doc = json.loads(raw.decode("utf-8", "replace") or "{}")
        except ValueError:
            doc = {}
        if status >= 400:
            msg = ((doc.get("error") or {}).get("message") if isinstance(doc, dict) else None) or f"HTTP {status}"
            msg = _redact(str(msg), key)[:400]
            code = ("credential_rejected" if status in (401, 403)
                    else "rate_limited" if status == 429 else "api_error")
            raise ProviderError(code, f"Gemini API HTTP {status}: {msg}")
        return doc if isinstance(doc, dict) else {}

    def submit(self, req: dict, key: str) -> str:
        model = req["model"]
        if not MODEL_RE.match(model):
            raise ProviderError("bad_argument", f"model {model!r} is not a veo-* model id")
        doc = self._call("POST", f"{BASE}/models/{model}:predictLongRunning", key, self.body(req))
        name = doc.get("name")
        if not isinstance(name, str) or not OP_RE.match(name) or ".." in name:
            raise ProviderError("api_error", "Gemini API returned no usable operation name")
        return name

    def poll(self, remote_id: str, key: str) -> dict:
        if not OP_RE.match(remote_id) or ".." in remote_id:
            raise ProviderError("api_error", "stored operation name is not valid")
        doc = self._call("GET", f"{BASE}/{urllib.parse.quote(remote_id, safe='/')}", key)
        if not doc.get("done"):
            return {"state": "running"}
        if doc.get("error"):
            err = doc["error"] if isinstance(doc["error"], dict) else {}
            return {"state": "failed", "error": _redact(str(err.get("message") or "operation failed"), key)[:400]}
        resp = (doc.get("response") or {}).get("generateVideoResponse") or {}
        samples = resp.get("generatedSamples") or []
        uri = ((samples[0] or {}).get("video") or {}).get("uri") if samples else None
        if not uri:
            reasons = resp.get("raiMediaFilteredReasons") or []
            why = "; ".join(str(r) for r in reasons)[:300] or "no video was returned"
            return {"state": "failed", "error": f"filtered or empty result: {why}"}
        return {"state": "succeeded", "result": {"uri": uri}}

    def fetch(self, result: dict, key: str, dest: str, max_bytes: int = MAX_VIDEO_BYTES) -> int:
        uri = result.get("uri") if isinstance(result, dict) else None
        host = urllib.parse.urlsplit(uri or "").hostname or ""
        if not (isinstance(uri, str) and uri.startswith("https://") and host.endswith(netio.KEY_HOST_SUFFIX)):
            raise ProviderError("api_error", "video URI is not an https googleapis.com address; refusing to send the key")
        try:
            return netio.download(uri, {"x-goog-api-key": key}, dest, max_bytes)
        except netio.NetError as exc:
            raise ProviderError("network_error", _redact(str(exc), key)) from exc

    @staticmethod
    def encode_image(data: bytes, mime: str) -> dict:
        return {"b64": base64.b64encode(data).decode("ascii"), "mime": mime}


register(VeoProvider())
