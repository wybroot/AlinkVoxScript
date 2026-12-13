import base64
import json
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from websockets.asyncio.client import connect

from app.api.viewer import listen
from app.models import AuditLog, LiveSession, Segment, User
from app.services.live.capture import CaptureRejected, CaptureTimings
from app.services.live.events import EventQueue, publish
from tests.test_jobs import jobs_env as jobs_env  # noqa: F401
from tests.test_live_capture import begin, capture, closed, live
from tests.test_live_capture import capture_env as capture_env  # noqa: F401
from tests.test_live_pipeline import message
from tests.test_live_sessions import create
from tests.test_live_sessions import live_env as live_env  # noqa: F401
from tests.test_live_vad import LabelDetector
from tests.test_transcription_pipeline import pipeline as pipeline  # noqa: F401
from tests.test_transcripts import login_other

pytestmark = pytest.mark.integration


def viewer(env, sid, headers=None, since=0, protocol="valid"):
    token = (headers or env["headers"])["Authorization"].split()[1]
    if protocol == "valid":
        protocol = "bearer." + base64.urlsafe_b64encode(token.encode()).decode().rstrip(
            "="
        )
    url = (
        env["ws_base"].replace("/capture/", "/live/") + str(sid) + f"?since_seq={since}"
    )
    return connect(
        url,
        subprotocols=[protocol] if protocol else None,
        proxy=None,
        ping_interval=None,
    )


async def join(ws):
    state = await message(ws)
    assert state["type"] == "session_state"
    assert (
        "capture_token_hash" not in state and "engine_snapshot_encrypted" not in state
    )
    backlog = await message(ws)
    assert backlog["type"] == "backlog"
    return backlog


async def test_two_viewers_and_capture_agree_with_reconnect(capture_env):
    env = capture_env
    _, other = await login_other(env)
    sid, token = await live(env)
    async with (
        capture(env, sid, token) as host,
        viewer(env, sid) as first,
        viewer(env, sid, other) as second,
    ):
        await begin(host)
        state = env["manager"].states[UUID(sid)]
        state.segmenter.detector = LabelDetector()
        assert (
            await join(first)
            == await join(second)
            == {"type": "backlog", "segments": [], "has_more": False}
        )
        await host.send(b"\1\0" * 32640)
        preview = await message(host)
        assert preview == await message(first) == await message(second)
        assert preview["type"] == "seg_partial"
        async with viewer(env, sid) as late:
            await join(late)
            assert await message(late) == preview
        await host.send(bytes(19200))
        final = await message(host)
        assert final == await message(first) == await message(second)
        assert final["seq"] == 1 and final["type"] == "seg_final"
        await second.close()
        await host.send(b"\2\0" * 24000)
        await host.send(bytes(19200))
        next_event = await message(first)
        assert next_event["type"] == "seg_final" and next_event["seq"] == 2
        async with viewer(env, sid, other, since=1) as again:
            rows = (await join(again))["segments"]
            assert [(r["seq"], r["text"]) for r in rows] == [(2, next_event["text"])]
            await publish(env["redis"], UUID(sid), next_event)
            change = {
                "type": "seg_revise",
                "seq": 2,
                "seg_id": "f-2",
                "text": "修正",
                "revised": True,
            }
            await publish(env["redis"], UUID(sid), change)
            assert await message(again) == change
            await env["manager"].abort(UUID(sid), "TEST_FAILURE")
            ended = await message(again)
            assert ended["type"] == "session_ended" and ended["failed"]
            await closed(again, 1000)


async def test_viewer_guards_and_read_only(capture_env):
    env = capture_env
    idle = await create(env)
    sid, _ = await live(env)
    for bad in [None, "bearer.x", "bearer.dGVzdA", "bearer.!!!!"]:
        async with viewer(env, sid, protocol=bad) as ws:
            await closed(ws, 4401)
    for invalid in [-1, 2**40, "bad"]:
        async with viewer(env, sid, since=invalid) as ws:
            await closed(ws, 4400)
    for invalid in [uuid4(), idle["id"]]:
        async with viewer(env, invalid) as ws:
            await closed(ws, 4010)
    async with viewer(env, sid) as ws:
        await join(ws)
        await ws.send('{"type":"stop"}')
        await closed(ws, 4403)
    async with env["factory"]() as db:
        assert (await db.get(LiveSession, UUID(sid))).status == "live"


async def test_viewer_join_audit_scoped_and_throttled(capture_env):
    env = capture_env
    sid, _ = await live(env)
    uid, other = await login_other(env)
    async with viewer(env, sid, protocol=None) as ws:
        await closed(ws, 4401)
    async with env["factory"]() as db:
        query = select(AuditLog).where(AuditLog.action == "live.viewer_join")
        assert await db.scalar(query) is None
    async with viewer(env, sid, other) as a, viewer(env, sid, other) as b:
        await join(a)
        await join(b)
    async with env["factory"]() as db:
        audit = (await db.scalars(query)).one()
        assert (
            audit.actor_id == uid
            and audit.target_id == UUID(sid)
            and audit.detail == {}
        )
        tid = (await db.get(LiveSession, UUID(sid))).transcript_id
    assert (
        await env["client"].get(f"/api/transcripts/{tid}", headers=other)
    ).status_code == 404


async def test_ended_backlog_pages_and_cursor(capture_env):
    env = capture_env
    sid, _ = await live(env)
    async with env["factory"].begin() as db:
        item = await db.get(LiveSession, UUID(sid))
        item.status = "ended"
        db.add_all(
            Segment(
                transcript_id=item.transcript_id,
                seq=i,
                start_ms=i * 10,
                end_ms=i * 10 + 10,
                text=str(i),
            )
            for i in range(1, 504)
        )
    async with viewer(env, sid, since=2) as ws:
        first = await join(ws)
        second = await message(ws)
        assert first["has_more"] and len(first["segments"]) == 500
        assert not second["has_more"]
        assert [r["seq"] for r in first["segments"] + second["segments"]] == list(
            range(3, 504)
        )
        assert (await message(ws))["type"] == "session_ended"
        await closed(ws, 1000)


async def test_viewer_heartbeat_rechecks_login_and_times_out(capture_env):
    env = capture_env
    sid, _ = await live(env)
    env["manager"].timings = CaptureTimings(ping=0.1, pong=0.15)
    async with viewer(env, sid) as ws:
        await join(ws)
        assert json.loads(await ws.recv()) == {"type": "ping"}
        await ws.send('{"type":"pong"}')
        assert json.loads(await ws.recv()) == {"type": "ping"}
        await closed(ws, 1001)
    async with viewer(env, sid) as ws:
        await join(ws)
        async with env["factory"].begin() as db:
            (await db.get(User, env["owner"])).status = "disabled"
        await closed(ws, 4401)


async def test_slow_viewer_drops_oldest_preview_then_disconnects():
    queue = EventQueue()
    queue.offer({"type": "seg_partial", "text": "old"})
    for i in range(199):
        queue.offer({"type": "seg_final", "seq": i})
    queue.offer({"type": "seg_revise", "seq": 1})
    assert len(queue.pending) == 200 and queue.pending[0]["seq"] == 0
    queue.offer({"type": "seg_partial", "text": "new"})
    assert not queue.overflow and len(queue.pending) == 200
    sub = AsyncMock()
    sub.get_message.return_value = {
        "type": "message",
        "data": '{"type":"session_ended"}',
    }
    with pytest.raises(CaptureRejected) as error:
        await listen(sub, queue)
    assert error.value.close_code == 1013 and queue.overflow
    sub.get_message.return_value = {"type": "subscribe"}
    with pytest.raises(CaptureRejected, match="INTERRUPTED"):
        await listen(sub, EventQueue())
