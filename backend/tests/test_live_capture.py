import asyncio
import json
import socket
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

import pytest
import uvicorn
from sqlalchemy import select
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from app.models import AuditLog, Job, LiveSession, User
from app.services.live.capture import CaptureTimings
from app.services.live.vad import VADUnavailable
from tests.test_jobs import jobs_env as jobs_env  # noqa: F401
from tests.test_live_sessions import create, start
from tests.test_live_sessions import live_env as live_env  # noqa: F401
from tests.test_transcription_pipeline import pipeline as pipeline  # noqa: F401

pytestmark = pytest.mark.integration


async def eventually(predicate, seconds=3):
    async with asyncio.timeout(seconds):
        while not predicate():  # noqa: ASYNC110 - external server/DB state has no Event
            await asyncio.sleep(0.01)


@pytest.fixture
async def capture_env(live_env: dict[str, Any]) -> AsyncIterator[dict[str, Any]]:
    env = live_env
    env["manager"].timings = CaptureTimings(
        ping=2, pong=2, grace=0.7, poll=0.02, start=1
    )
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(128)
    env["ws_base"] = f"ws://127.0.0.1:{sock.getsockname()[1]}/ws/capture/"
    server = uvicorn.Server(
        uvicorn.Config(
            env["app"],
            lifespan="off",
            ws="websockets-sansio",
            ws_max_size=65536,
            ws_max_queue=16,
            access_log=False,
            log_config=None,
            log_level="warning",
            proxy_headers=False,
        )
    )
    task = asyncio.create_task(server.serve(sockets=[sock]))
    await eventually(lambda: server.started)
    try:
        yield env
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, 5)
        sock.close()


def capture(env, sid, token=None, **kwargs):
    return connect(
        env["ws_base"] + str(sid),
        subprotocols=["capture." + token] if token else None,
        proxy=None,
        ping_interval=None,
        open_timeout=3,
        close_timeout=1,
        **kwargs,
    )


async def begin(ws, *, source="browser"):
    state = json.loads(await ws.recv())
    assert state["type"] == "state" and state["status"] in ("live", "ending")
    assert ws.subprotocol is None
    await ws.send(
        json.dumps({"type": "start", "source_type": source, "device_name": "Test"})
    )
    return state


async def closed(ws, expected):
    async with asyncio.timeout(3):
        with pytest.raises(ConnectionClosed) as exc:
            while True:
                await ws.recv()
    assert exc.value.rcvd.code == expected


async def live(env):
    sid = (await create(env, save_audio=False))["id"]
    token = (await start(env, sid))["capture_token"]
    return sid, token


async def test_agent_handoff_and_source_protection(capture_env):
    env = capture_env
    sid = (await create(env))["id"]
    client, headers = env["client"], env["headers"]
    path = f"/api/live-sessions/{sid}"
    result = await client.post(path + "/start?source_type=agent", headers=headers)
    token = result.json()["capture_token"]
    assert result.headers["cache-control"] == "no-store"
    async with capture(env, sid, token) as ws:
        await begin(ws, source="agent")
        bad = await client.post(
            path + "/rotate-capture-token?source_type=browser", headers=headers
        )
        assert bad.status_code == 409
        await ws.send(bytes(3200))
        await eventually(
            lambda: env["manager"].states[UUID(sid)].pcm.received_samples == 1600
        )
        detail = await client.get(path, headers=headers)
        assert (
            detail.json()["capture_connected"] and detail.json()["received_ms"] == 100
        )
        assert detail.json()["source_type"] == "agent" and token not in detail.text
        rotated = await client.post(
            path + "/rotate-capture-token?source_type=agent", headers=headers
        )
        assert rotated.json()["capture_token"] != token
        await closed(ws, 4001)


async def test_browser_receipt_tracks_pcm_not_socket_uptime(capture_env):
    env = capture_env
    sid, token = await live(env)
    async with capture(env, sid, token) as ws:
        await begin(ws)
        for count in (1, 2, 3):
            await ws.send(b"\1\0" * 320)
            await eventually(
                lambda n=count: (
                    env["manager"].states[UUID(sid)].pcm.received_samples == n * 320
                )
            )
            detail = await env["client"].get(
                f"/api/live-sessions/{sid}", headers=env["headers"]
            )
            assert detail.json()["capture_connected"]
            assert detail.json()["received_ms"] == count * 20


async def test_capture_subprotocol_authentication_and_single_connection(capture_env):
    env = capture_env
    sid, token = await live(env)
    for target, supplied in [
        (sid, None),
        (sid, "x" * 43),
        (str(uuid4()), token),
        ("bad", token),
    ]:
        async with capture(env, target, supplied) as ws:
            await closed(ws, 4001)
    async with connect(env["ws_base"] + sid + "?token=" + token, proxy=None) as ws:
        await closed(ws, 4001)
    async with capture(env, sid, token) as first:
        await begin(first)
        async with capture(env, sid, token) as second:
            await closed(second, 4009)
        await first.send(b"\1\0" * 320)
        await eventually(
            lambda: env["manager"].states[UUID(sid)].pcm.received_samples == 320
        )
    async with env["factory"]() as db:
        assert (await db.get(LiveSession, UUID(sid))).source_type == "browser"


async def test_reconnect_replays_unsent_pcm_without_resetting_sample_clock(capture_env):
    env = capture_env
    sid, token = await live(env)
    pcm = b"\1\0" * 960
    async with capture(env, sid, token) as ws:
        await begin(ws)
        await ws.send(pcm[:320])  # 10ms
        await ws.send(pcm[320:1601])  # 40ms plus one carried byte
        await eventually(
            lambda: env["manager"].states[UUID(sid)].pcm.received_bytes == 1601
        )
    state = env["manager"].states[UUID(sid)]
    await eventually(lambda: state.connection is None)
    await asyncio.sleep(0.1)
    async with capture(env, sid, token) as ws:
        await begin(ws)
        await ws.send(pcm[1601:])  # Only unsent audio is replayed.
        await eventually(lambda: state.pcm.received_samples == 960)
        assert env["manager"].states[UUID(sid)] is state
        assert state.pcm.audio_between(0, 960) == pcm
        assert state.pcm.pending_bytes == 0


async def test_token_rotation_revokes_idle_socket_and_keeps_audio(capture_env):
    env = capture_env
    sid, token = await live(env)
    async with capture(env, sid, token) as old:
        await begin(old)
        await old.send(b"\1\0" * 320)
        await eventually(
            lambda: env["manager"].states[UUID(sid)].pcm.received_samples == 320
        )
        response = await env["client"].post(
            f"/api/live-sessions/{sid}/rotate-capture-token", headers=env["headers"]
        )
        new_token = response.json()["capture_token"]
        await closed(old, 4001)
    async with capture(env, sid, token) as rejected:
        await closed(rejected, 4001)
    async with capture(env, sid, new_token) as ws:
        await begin(ws)
        await ws.send(b"\2\0" * 320)
        state = env["manager"].states[UUID(sid)]
        await eventually(lambda: state.pcm.received_samples == 640)
        assert state.pcm.audio_between(0, 640) == b"\1\0" * 320 + b"\2\0" * 320


@pytest.mark.parametrize(
    "field,value", [("status", "disabled"), ("must_change_password", True)]
)
async def test_host_security_change_revokes_capture(capture_env, field, value):
    env = capture_env
    sid, token = await live(env)
    async with capture(env, sid, token) as ws:
        await begin(ws)
        async with env["factory"].begin() as db:
            setattr(await db.get(User, env["owner"]), field, value)
        await closed(ws, 4001)


@pytest.mark.parametrize(
    "message",
    [
        b"\0" * 640,
        "not-json",
        "null",
        '{"type":"start","source_type":"browser","device_name":"x","sample_rate":48000}',
        '{"type":"start","source_type":"browser","device_name":"x","channels":2}',
        '{"type":"start","source_type":"unknown","device_name":"x"}',
        '{"type":"start","source_type":"agent","device_name":"x","token":"private"}',
        "x" * 4097,
    ],
)
async def test_capture_rejects_bad_first_frame(capture_env, message):
    env = capture_env
    sid, token = await live(env)
    async with capture(env, sid, token) as ws:
        assert json.loads(await ws.recv())["type"] == "state"
        await ws.send(message)
        await closed(ws, 4011)
    assert env["manager"].states[UUID(sid)].pcm.received_bytes == 0


async def test_capture_source_cannot_change_and_unknown_controls_rejected(capture_env):
    env = capture_env
    sid, token = await live(env)
    async with capture(env, sid, token) as ws:
        await begin(ws)
        await ws.send('{"type":"unexpected"}')
        await closed(ws, 4011)
    async with capture(env, sid, token) as ws:
        await begin(ws, source="agent")
        await closed(ws, 4011)


async def test_heartbeat_pong_timeout_and_disconnected_failure(capture_env):
    env = capture_env
    env["manager"].timings = CaptureTimings(
        ping=0.08, pong=0.12, grace=0.15, poll=0.01, start=1
    )
    sid, token = await live(env)
    async with capture(env, sid, token) as ws:
        await begin(ws)
        for _ in range(2):
            assert json.loads(await ws.recv()) == {"type": "ping"}
            await ws.send('{"type":"pong"}')
        assert json.loads(await ws.recv()) == {"type": "ping"}
        await closed(ws, 1001)
    async with asyncio.timeout(3):
        while True:
            async with env["factory"]() as db:
                session = await db.get(LiveSession, UUID(sid))
                if session.status == "failed":
                    break
            await asyncio.sleep(0.02)
    assert session.capture_token_hash is None and session.ended_at is not None
    async with capture(env, sid, token) as ws:
        await closed(ws, 4010)


async def test_start_timeout_and_oversized_binary(capture_env):
    env = capture_env
    env["manager"].timings = CaptureTimings(start=0.08, poll=0.01)
    sid, token = await live(env)
    async with capture(env, sid, token) as ws:
        await closed(ws, 4011)
    async with capture(env, sid, token) as ws:
        await begin(ws)
        await ws.send(b"\0" * 65537)
        await closed(ws, 1009)  # Transport bound, before application allocation.


@pytest.mark.parametrize("via_ws", [False, True])
async def test_stop_freezes_audio_and_keeps_only_existing_capture_grace(
    capture_env, via_ws, monkeypatch
):
    from app.services.live.finalize import finalize

    async def delayed(*args):
        await asyncio.sleep(0.35)
        await finalize(*args)

    monkeypatch.setattr("app.services.live.capture.finalize", delayed)
    env = capture_env
    sid, token = await live(env)
    async with capture(env, sid, token) as ws:
        await begin(ws)
        await ws.send(b"\1\0" * 320)
        state = env["manager"].states[UUID(sid)]
        await eventually(lambda: state.pcm.received_samples == 320)
        if via_ws:
            await ws.send('{"type":"stop"}')
        else:
            response = await env["client"].post(
                f"/api/live-sessions/{sid}/stop", headers=env["headers"]
            )
            assert response.status_code == 202
        message = json.loads(await ws.recv())
        assert message["type"] == "state" and message["status"] == "ending"
        await ws.send(b"\2\0" * 640)
        await asyncio.sleep(0.05)
        assert state.pcm.received_samples == 320
    async with capture(env, sid, token) as ws:
        assert (await begin(ws))["status"] == "ending"
        await ws.send(b"\3\0" * 320)
        await asyncio.sleep(0.03)
        assert state.pcm.received_samples == 320
    await eventually(lambda: UUID(sid) not in env["manager"].states)
    async with capture(env, sid, token) as ws:
        await closed(ws, 4010)
    async with env["factory"].begin() as db:
        assert (
            len((await db.scalars(select(Job).where(Job.ref_id == UUID(sid)))).all())
            == 1
        )
        if via_ws:
            audit = await db.scalar(
                select(AuditLog).where(
                    AuditLog.target_id == UUID(sid), AuditLog.action == "live.stop"
                )
            )
            assert str(audit.ip) == "127.0.0.1" and audit.actor_id == env["owner"]
        assert (await db.get(LiveSession, UUID(sid))).status == "ended"
    second, token2 = await live(env)
    await env["client"].post(
        f"/api/live-sessions/{second}/stop", headers=env["headers"]
    )
    async with capture(env, second, token2) as ws:
        await closed(ws, 4010)  # A new collector cannot enter during ending.


@pytest.mark.slow
async def test_default_thirty_second_reconnect_window(capture_env):
    env = capture_env
    env["manager"].timings = CaptureTimings()
    sid, token = await live(env)
    async with capture(env, sid, token) as ws:
        await begin(ws)
        await ws.send(b"\1\0" * 320)
        state = env["manager"].states[UUID(sid)]
        await eventually(lambda: state.pcm.received_samples == 320)
    await eventually(lambda: state.connection is None)
    await asyncio.sleep(25)
    async with capture(env, sid, token) as ws:
        await begin(ws)
        await ws.send(b"\2\0" * 320)
        await eventually(lambda: state.pcm.received_samples == 640)
    await eventually(lambda: state.connection is None)
    await asyncio.sleep(31)
    async with capture(env, sid, token) as ws:
        await closed(ws, 4010)
    async with env["factory"]() as db:
        assert (await db.get(LiveSession, UUID(sid))).status == "failed"


async def test_ws_pcm_reaches_vad_and_reconnect_preserves_recurrent_state(capture_env):
    from tests.test_live_vad import LabelDetector

    env = capture_env
    sid, token = await live(env)
    async with capture(env, sid, token) as ws:
        await begin(ws)
        state = env["manager"].states[UUID(sid)]
        segmenter = state.segmenter
        segmenter.detector = LabelDetector()
        await ws.send(b"\1\0" * 16000)
        await eventually(lambda: segmenter.received_samples == 16000)
    await eventually(lambda: state.connection is None)
    async with capture(env, sid, token) as ws:
        await begin(ws)
        assert state.segmenter is segmenter
        await ws.send(b"\1\0" * 16000)
        await ws.send(bytes(9600 * 2))
        await eventually(lambda: segmenter.cut_count == 1)
        cut = segmenter.last_cut
        assert cut.start_ms == 0 and 2500 <= cut.end_ms <= 2532
        assert not cut.forced
        assert cut.pcm == state.pcm.audio_between(cut.start_sample, cut.end_sample)


async def test_vad_failure_fails_session_without_fake_output(capture_env):
    class Unavailable:
        def predict(self, pcm):
            raise VADUnavailable("private-path-or-token")

    env = capture_env
    sid, token = await live(env)
    async with capture(env, sid, token) as ws:
        await begin(ws)
        env["manager"].states[UUID(sid)].segmenter.detector = Unavailable()
        await ws.send(bytes(1280))
        message = json.loads(await ws.recv())
        assert message["type"] == "error" and message["code"] == "ENGINE_UNAVAILABLE"
        assert "private" not in str(message)
        await closed(ws, 4010)
    await eventually(lambda: UUID(sid) not in env["manager"].states)
    async with env["factory"]() as db:
        assert (await db.get(LiveSession, UUID(sid))).status == "failed"


async def test_live_start_and_capture_wait_for_startup_recovery(capture_env):
    env = capture_env
    sid, token = await live(env)
    idle = await create(env)
    env["manager"].ready = False
    response = await env["client"].post(
        f"/api/live-sessions/{idle['id']}/start", headers=env["headers"]
    )
    assert (
        response.status_code == 503
        and response.json()["code"] == "LIVE_BACKEND_UNAVAILABLE"
    )
    async with capture(env, sid, token) as ws:
        await closed(ws, 4010)
    env["manager"].ready = True
