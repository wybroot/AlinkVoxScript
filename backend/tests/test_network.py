import asyncio
import os
import struct
from time import monotonic
from uuid import UUID

import pytest

from app.models import LiveSession, SystemSetting, Transcript
from app.services.engines import snapshot
from app.services.live import network
from tests.test_jobs import jobs_env as jobs_env  # noqa: F401
from tests.test_live_capture import eventually
from tests.test_live_sessions import create
from tests.test_live_sessions import live_env as live_env  # noqa: F401
from tests.test_transcription_pipeline import pipeline as pipeline  # noqa: F401
from tests.test_transcripts import login_other

pytestmark = pytest.mark.integration
CONFIG = "/api/admin/settings/audio-source"


async def test_audio_source_probe(live_env, monkeypatch):
    client, headers = live_env["client"], live_env["headers"]
    url = CONFIG + "/test"
    assert (await client.post(url, headers=headers)).status_code == 409
    _, other = await login_other(live_env)
    assert (await client.post(url, headers=other)).status_code == 403
    await client.put(
        CONFIG, headers=headers, json={"url": "rtsp://user:secret@localhost/a"}
    )
    closed = []

    async def fake(source):
        try:
            if isinstance(response, Exception):
                raise response
            if response is not None:
                yield response
        finally:
            closed.append(True)

    monkeypatch.setattr("app.api.admin_settings.frames", fake)
    for case, expected in [
        (bytes(3200), {"ok": True, "silent": True}),
        (b"x" * 3200, {"ok": True, "silent": False}),
        (TimeoutError("secret"), {"ok": False, "issue": "timeout"}),
        (OSError("secret"), {"ok": False, "issue": "unavailable"}),
        (None, {"ok": False, "issue": "no_audio"}),
        (bytes(6), {"ok": False, "issue": "no_audio"}),
    ]:
        response = case
        result = await client.post(url, headers=headers)
        assert result.json() == expected
        assert closed.pop()
    assert network.issue(StopAsyncIteration(), True) == "disconnected"


@pytest.mark.parametrize("provider", ["funasr", "faster_whisper"])
async def test_live_engine_choices_and_snapshot(live_env, provider):
    env = live_env
    client, headers = env["client"], env["headers"]
    config = (
        {"base_url": "ws://localhost:10095"}
        if provider == "funasr"
        else {"model": "large-v3"}
    )
    result = await client.post(
        "/api/admin/engines",
        headers=headers,
        json={"name": "实时", "kind": "asr", "provider": provider, "config": config},
    )
    assert result.status_code == 201, result.text
    eid = result.json()["id"]
    if provider == "funasr":
        response = await client.patch(
            "/api/admin/engines/" + eid, headers=headers, json={"is_default": True}
        )
        assert response.status_code == 409
    _, other = await login_other(env)
    choices = await client.get("/api/live-sessions/engines", headers=other)
    assert "localhost" not in choices.text
    assert any(
        e["id"] == eid and e["cantonese"] == (provider == "faster_whisper")
        for e in choices.json()
    )
    sid = UUID(
        (
            await create(
                env,
                engine_id=eid,
                hotwords=["声笺", "声笺"],
                language="yue" if provider == "faster_whisper" else "zh",
            )
        )["id"]
    )
    other_sid = UUID((await create(env, engine_id=eid))["id"])
    async with env["factory"]() as db:
        item = await db.get(LiveSession, sid)
        assert "声笺" not in item.engine_snapshot_encrypted
        engine = snapshot(env["settings"], item.engine_snapshot_encrypted)
        if provider == "funasr":
            assert engine.config["hotwords"] == {"声笺": 20}
        else:
            assert engine.hotwords == ("声笺",)
        another = await db.get(LiveSession, other_sid)
        next_engine = snapshot(env["settings"], another.engine_snapshot_encrypted)
        assert not next_engine.hotwords and "hotwords" not in next_engine.config


async def test_rtsp_reconnect(live_env, monkeypatch):
    env = live_env
    client, headers = env["client"], env["headers"]
    seconds = int(os.getenv("RTSP_SECONDS", "5"))
    if seconds < 600:
        monkeypatch.setattr(network, "RETRY_SECONDS", 0.2)
    plays = 0
    finished = asyncio.Event()

    async def serve(reader, writer):
        nonlocal plays
        try:
            while True:
                packet = await reader.readuntil(b"\r\n\r\n")
                cmd, url, *_ = packet.decode().split()
                seq = packet.split(b"CSeq: ")[1].splitlines()[0].decode()
                response = f"RTSP/1.0 200 OK\r\nCSeq: {seq}\r\n"
                if cmd == "OPTIONS":
                    response += "Public: OPTIONS, DESCRIBE, SETUP, PLAY, TEARDOWN\r\n"
                if cmd == "DESCRIBE":
                    sdp = (
                        "v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\ns=audio\r\nt=0 0\r\n"
                        "m=audio 0 RTP/AVP 0\r\na=control:track1\r\n"
                    )
                    response += "Content-Type: application/sdp\r\n"
                    response += f"Content-Length: {len(sdp)}\r\n\r\n{sdp}"
                elif cmd == "SETUP":
                    response += "Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n"
                    response += "Session: test;timeout=1800\r\n\r\n"
                else:
                    response += "Session: test\r\n\r\n"
                writer.write(response.encode())
                if cmd == "PLAY":
                    break
            plays += 1
            start = monotonic()
            for i in range(seconds * 50):
                # Interleaved TCP, RTP payload type 0 (8 kHz PCMU).
                writer.write(
                    struct.pack("!BBHBBHII", 36, 0, 172, 128, 0, i % 65536, i * 160, 7)
                    + b"\xff" * 160
                )
                await writer.drain()
                await asyncio.sleep(start + (i + 1) / 50 - monotonic())
            finished.set()
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()

    sid = UUID((await create(env, save_audio=False))["id"])
    path = f"/api/live-sessions/{sid}"
    async with await asyncio.start_server(serve, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        url = f"rtsp://name:secret@127.0.0.1:{port}/audio"
        saved = await client.put(
            CONFIG, json={"url": url, "channel": 1}, headers=headers
        )
        assert saved.status_code == 200, saved.text
        assert "secret" not in (await client.get(CONFIG, headers=headers)).text
        async with env["factory"]() as db:
            assert "secret" not in str(
                (await db.get(SystemSetting, network.SETTING)).value
            )
        result = await client.post(path + "/start-stream", headers=headers)
        assert result.status_code == 200, result.text
        assert result.json()["source_type"] == "stream" and "secret" not in result.text
        assert (
            await client.post(path + "/rotate-capture-token", headers=headers)
        ).status_code == 409
        state = env["manager"].states[sid]
        async with asyncio.timeout(seconds + 20):
            while not finished.is_set():
                assert plays <= 1 and not state.stream_task.done()
                await asyncio.sleep(0.2)
            await eventually(lambda: state.pcm.received_samples >= seconds * 15900)
            first = state.pcm.received_samples
            assert plays == 1
            while plays < 2 or state.pcm.received_samples <= seconds * 16000 + 1600:  # noqa: ASYNC110
                await asyncio.sleep(0.05)
            assert state.stream_status == "receiving"
            print(
                f"RTSP {seconds}s: {first} samples; plays={plays}; "
                f"resumed={state.pcm.received_samples}"
            )
            assert (
                await client.post(path + "/stop", headers=headers)
            ).status_code == 202
            await eventually(lambda: sid not in env["manager"].states)
        async with env["factory"]() as db:
            session = await db.get(LiveSession, sid)
            assert session.status == "ended"
            assert (
                await db.get(Transcript, session.transcript_id)
            ).duration_ms >= seconds * 1000


async def test_stream_permissions_and_configuration(live_env):
    env = live_env
    client, headers = env["client"], env["headers"]
    _, other = await login_other(env)
    assert (await client.get(CONFIG, headers=other)).status_code == 403
    for url in [
        "file:///tmp/a",
        "srt://example",
        "rtsp://",
        "rtsp://host:0",
        "rtsp://a b",
    ]:
        assert (
            await client.put(CONFIG, headers=headers, json={"url": url})
        ).status_code in (400, 422)
    assert (
        await client.put(CONFIG, headers=headers, json={"url": "srt://host:9000"})
    ).status_code == 200
    assert (await client.delete(CONFIG, headers=headers)).json() == {
        "configured": False
    }
    assert (await client.get(CONFIG, headers=headers)).json() == {"configured": False}
