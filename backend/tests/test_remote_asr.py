import json
import threading
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.errors import AppError
from app.services.asr.base import AudioRef, TranscriptResult
from app.services.asr.faster_whisper import FasterWhisperEngine
from app.services.asr.registry import build_engine
from asr_service.main import create_app

TOKEN = "test" * 10


def test_service(monkeypatch):
    monkeypatch.setenv("ASR_SERVICE_TOKEN", TOKEN)
    monkeypatch.setenv("MODEL_IDLE_UNLOAD_MINUTES", "0.001")
    monkeypatch.setattr(FasterWhisperEngine, "ensure_loaded", lambda self: None)

    async def transcribe(self, audio, **kwargs):
        assert audio.path.stat().st_size > 0
        return TranscriptResult(language=kwargs["language"], duration_ms=500)

    monkeypatch.setattr(FasterWhisperEngine, "transcribe", transcribe)
    cfg = {"model": "tiny"}
    opts = {"config": cfg, "language": "en"}
    with TestClient(create_app()) as c:
        assert c.get("/healthz").status_code == 200
        assert c.get("/v1/models").status_code == 401
        c.headers.update({"Authorization": "Bearer " + TOKEN})
        assert c.post("/v1/load", json=cfg).json()["loaded"] == "tiny"
        assert c.get("/v1/models").json()["loaded"] == "tiny"
        assert (
            c.post(
                "/v1/transcribe",
                content=b"audio",
                headers={"x-asr-options": json.dumps(opts)},
            ).json()["duration_ms"]
            == 500
        )
        with c.websocket_connect(
            "/v1/stream", headers={"Authorization": "Bearer " + TOKEN}
        ) as ws:
            ws.send_json(opts)
            ws.send_bytes(bytes(16000))
            assert ws.receive_json()["type"] == "partial"
            ws.send_json({"type": "stop"})
            assert ws.receive_json()["type"] == "final"
        time.sleep(0.2)
        assert c.get("/v1/models").json()["loaded"] is None


async def test_remote_progress_and_outage(tmp_path, monkeypatch):
    from pydantic import SecretStr

    from app.services.asr.remote_engine import RemoteEngine

    settings = get_settings().model_copy(
        update={"asr_service_url": "http://asr", "asr_service_token": SecretStr(TOKEN)}
    )
    adapter = build_engine("faster_whisper", {}, settings)

    def respond(req):
        assert req.headers["Authorization"] == "Bearer " + TOKEN
        if req.url.path == "/v1/load":
            raise httpx.ConnectError("offline")
        return httpx.Response(200, json={"language": "en", "duration_ms": 500})

    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: client(transport=httpx.MockTransport(respond), **kwargs),
    )
    assert isinstance(adapter, RemoteEngine)
    with pytest.raises(AppError, match="ENGINE_UNAVAILABLE"):
        await adapter.ensure_loaded()
    path = tmp_path / "a.wav"
    path.write_bytes(b"test")
    current = threading.get_ident()
    seen = []

    def progress(done, total):
        assert threading.get_ident() != current
        seen.append((done, total))

    await adapter.transcribe(AudioRef(path, progress), language="en")
    assert seen == [(500, 500)]
