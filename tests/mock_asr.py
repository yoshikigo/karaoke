"""In-process mock of the OpenAI-compatible asr-server, used with httpx.MockTransport."""
import json

import httpx


def make_transport(mode: str = "words", models=("breeze-asr-25", "large-v3"), language="zh", calls=None,
                   response: dict | None = None):
    calls = calls if calls is not None else []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        if req.url.path.endswith("/models"):
            return httpx.Response(200, json={"object": "list", "data": [{"id": m} for m in models]})
        if req.url.path.endswith("/audio/transcriptions"):
            body = req.content.decode("latin-1")
            if mode == "custom":
                return httpx.Response(200, json=response)
            wants_words = "timestamp_granularities" in body
            if mode == "reject_words" and wants_words:
                return httpx.Response(422, json={"detail": "unsupported"})
            res = {"text": "你是我的眼 帶我領略四季的變換", "duration": 10.0}
            if mode != "nolang":
                res["language"] = language
            res["segments"] = [
                {"start": 1.0, "end": 3.0, "text": "你是我的眼"},
                {"start": 3.5, "end": 7.0, "text": "帶我領略四季的變換"},
                {"start": 7.5, "end": 8.0, "text": "謝謝觀看"},
            ]
            if mode == "words" and wants_words:
                res["words"] = [{"start": 1.0, "end": 1.4, "word": "你"}, {"start": 1.4, "end": 1.8, "word": "是"},
                                {"start": 1.8, "end": 2.2, "word": "我的"}, {"start": 2.2, "end": 3.0, "word": "眼"}]
            if mode == "text":
                return httpx.Response(200, text=json.dumps(res), headers={"content-type": "text/plain"})
            return httpx.Response(200, json=res)
        return httpx.Response(404)

    return httpx.MockTransport(handler), calls
