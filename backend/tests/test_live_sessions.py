from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import func, select

from app.models import (
    AuditLog,
    EngineConfig,
    Folder,
    Job,
    LiveSession,
    Segment,
    Transcript,
)
from app.services.engines import snapshot
from app.services.live.capture import CaptureManager
from app.services.live.sessions import fail_session, recover_active
from app.services.sessions import digest
from tests.test_jobs import jobs_env as jobs_env  # noqa: F401
from tests.test_transcription_pipeline import pipeline as pipeline  # noqa: F401
from tests.test_transcripts import login_other

pytestmark = pytest.mark.integration


@pytest.fixture
async def live_env(pipeline: dict[str, Any]) -> AsyncIterator[dict[str, Any]]:
    manager = CaptureManager(
        pipeline["app"].state.engine, pipeline["redis"], pipeline["settings"]
    )
    await manager.recover()
    pipeline["app"].state.capture_manager = manager
    pipeline["manager"] = manager
    yield pipeline
    await manager.close()
    async with pipeline["factory"]() as db:
        ids = (await db.scalars(select(LiveSession.id))).all()
    for sid in ids:
        await pipeline["redis"].delete(f"live:state:{sid}", f"live:partial:{sid}")


async def create(env, **fields):
    response = await env["client"].post(
        "/api/live-sessions",
        headers=env["headers"],
        json={"title": "实时会话验收", **fields},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def start(env, sid):
    response = await env["client"].post(
        f"/api/live-sessions/{sid}/start", headers=env["headers"]
    )
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


@pytest.fixture
def pending_finalize(live_env, monkeypatch):
    # Hold the job at the transaction boundary to test pre-completion states.
    manager = live_env["manager"]
    monkeypatch.setattr(manager, "finish", manager.ending)


async def test_live_state_machine_transcript_token_and_finalize_job(
    live_env, pending_finalize
):
    env = live_env
    async with env["factory"].begin() as db:
        folder = Folder(owner_id=env["owner"], name="Archive")
        db.add(folder)
        await db.flush()
        fid = folder.id
    session = await create(env, folder_id=str(fid), save_audio=False, diarize=True)
    sid = session["id"]
    assert session["status"] == "idle" and session["transcript_id"] is None
    assert session["diarize"] is False and session["save_audio"] is False
    assert not any(
        k in session
        for k in ("capture_token_hash", "engine_snapshot_encrypted", "capture_token")
    )
    assert (
        await env["client"].post(
            f"/api/live-sessions/{sid}/stop", headers=env["headers"]
        )
    ).status_code == 409
    token = await start(env, sid)
    assert token["ws_url"] == f"/ws/capture/{sid}" and "?" not in token["ws_url"]
    assert len(token["capture_token"]) >= 40
    assert (
        await env["client"].post(
            f"/api/live-sessions/{sid}/start", headers=env["headers"]
        )
    ).json()["code"] == "SESSION_STATE_INVALID"
    async with env["factory"]() as db:
        session = await db.get(LiveSession, UUID(sid))
        tid = session.transcript_id
        transcript = await db.get(Transcript, tid)
        assert transcript.status == "processing" and transcript.source_type == "live"
        assert transcript.folder_id == fid and not transcript.audio_saved
        assert session.capture_token_hash == digest(token["capture_token"])
        assert token["capture_token"] not in session.engine_snapshot_encrypted
    rotated = await env["client"].post(
        f"/api/live-sessions/{sid}/rotate-capture-token", headers=env["headers"]
    )
    assert (
        rotated.status_code == 200
        and rotated.json()["capture_token"] != token["capture_token"]
    )
    async with env["factory"]() as db:
        assert (await db.get(LiveSession, UUID(sid))).capture_token_hash == digest(
            rotated.json()["capture_token"]
        )
    stopped = await env["client"].post(
        f"/api/live-sessions/{sid}/stop", headers=env["headers"]
    )
    assert stopped.status_code == 202 and stopped.json()["status"] == "ending"
    jid = UUID(stopped.json()["job_id"])
    result = await env["client"].get(f"/api/jobs/{jid}", headers=env["headers"])
    assert (
        result.status_code == 200
        and result.json()["type"] == "live_finalize"
        and result.json()["status"] == "queued"
    )
    assert (
        await env["client"].post(f"/api/jobs/{jid}/cancel", headers=env["headers"])
    ).status_code == 409
    for action in ("start", "stop", "rotate-capture-token"):
        assert (
            await env["client"].post(
                f"/api/live-sessions/{sid}/{action}", headers=env["headers"]
            )
        ).status_code == 409
    async with env["factory"]() as db:
        assert (await db.get(Transcript, tid)).status == "processing"
        assert await db.scalar(select(func.count()).select_from(Transcript)) == 1
        assert await db.scalar(select(func.count()).select_from(Job)) == 1
        actions = (await db.scalars(select(AuditLog.action))).all()
        assert {
            "live.create",
            "live.start",
            "live.stop",
            "live.capture_token_rotated",
            "live.diarize_ignored",
        } <= set(actions)
    state = await env["redis"].hgetall(f"live:state:{sid}")
    assert (
        state[b"status"] == b"ending"
        and 0 < await env["redis"].ttl(f"live:state:{sid}") <= 43200
    )


async def test_global_start_is_serialized_and_ending_retains_capacity(
    live_env, pending_finalize
):
    import asyncio

    env = live_env
    a, b = await create(env), await create(env)

    async def request(sid):
        return await env["client"].post(
            f"/api/live-sessions/{sid}/start", headers=env["headers"]
        )

    results = await asyncio.gather(request(a["id"]), request(b["id"]))
    assert sorted(r.status_code for r in results) == [200, 409]
    loser = next(r for r in results if r.status_code == 409)
    assert loser.json()["code"] == "LIVE_CONCURRENCY_LIMIT"
    winner = a if results[0].status_code == 200 else b
    waiting = b if winner == a else a
    assert (
        await env["client"].post(
            f"/api/live-sessions/{winner['id']}/stop", headers=env["headers"]
        )
    ).status_code == 202
    assert (await request(waiting["id"])).json()["code"] == "LIVE_CONCURRENCY_LIMIT"
    async with env["factory"].begin() as db:
        await fail_session(db, env["redis"], UUID(winner["id"]), "TEST_FAILURE")
    assert (await request(waiting["id"])).status_code == 200
    async with env["factory"]() as db:
        assert await db.scalar(select(func.count()).select_from(Transcript)) == 2


async def test_live_viewer_reads_backlog_but_cannot_control_even_as_admin(live_env):
    env = live_env
    item = await create(env)
    sid = item["id"]
    uid, h = await login_other(env, role="admin")
    for path in (
        "/api/live-sessions",
        f"/api/live-sessions/{sid}",
        f"/api/live-sessions/{sid}/segments",
    ):
        method = "POST" if path == "/api/live-sessions" else "GET"
        assert (
            await env["client"].request(
                method, path, json={"title": "x"} if method == "POST" else None
            )
        ).status_code == 401
    assert (
        await env["client"].get(f"/api/live-sessions/{sid}", headers=h)
    ).status_code == 200
    for action in ("start", "stop", "rotate-capture-token"):
        assert (
            await env["client"].post(f"/api/live-sessions/{sid}/{action}", headers=h)
        ).status_code == 403
    await start(env, sid)
    async with env["factory"].begin() as db:
        session = await db.get(LiveSession, UUID(sid))
        tid = session.transcript_id
        for n in range(1, 4):
            db.add(
                Segment(
                    transcript_id=tid,
                    seq=n,
                    start_ms=(n - 1) * 1000,
                    end_ms=n * 1000,
                    text=f"片段{n}",
                )
            )
    response = await env["client"].get(
        f"/api/live-sessions/{sid}/segments?since_seq=1&limit=1", headers=h
    )
    assert response.json()["has_more"] and [
        s["seq"] for s in response.json()["segments"]
    ] == [2]
    response = await env["client"].get(
        f"/api/live-sessions/{sid}/segments?since_seq=2", headers=h
    )
    assert not response.json()["has_more"] and [
        s["seq"] for s in response.json()["segments"]
    ] == [3]
    # A session link grants live read access, not private transcript membership.
    assert (
        await env["client"].get(f"/api/transcripts/{tid}", headers=h)
    ).status_code == 404
    stopped = await env["client"].post(
        f"/api/live-sessions/{sid}/stop", headers=env["headers"]
    )
    assert (
        await env["client"].get("/api/jobs/" + stopped.json()["job_id"], headers=h)
    ).status_code == 404
    assert (
        await env["client"].get("/api/live-sessions/" + str(uuid4()), headers=h)
    ).status_code == 404
    assert (
        await env["client"].get(
            f"/api/live-sessions/{sid}/segments?since_seq=-1", headers=h
        )
    ).status_code == 422
    assert (
        await env["client"].get(
            f"/api/live-sessions/{sid}/segments?limit=501", headers=h
        )
    ).status_code == 422


async def test_live_configuration_snapshot_and_validation(live_env):
    env = live_env
    uid, _ = await login_other(env)
    async with env["factory"].begin() as db:
        folder = Folder(owner_id=uid, name="Private")
        db.add(folder)
        await db.flush()
        fid = folder.id
    for fields, code in [
        ({"title": " "}, 422),
        ({"title": "secret\nx"}, 422),
        ({"language": "auto"}, 422),
        ({"source_type": "agent"}, 422),
        ({"folder_id": str(fid)}, 404),
        ({"folder_id": str(uuid4())}, 404),
        ({"engine_id": str(uuid4())}, 503),
        ({"diarize": True}, 503),
        ({"save_audio": "false"}, 422),
    ]:
        response = await env["client"].post(
            "/api/live-sessions",
            headers=env["headers"],
            json={"title": "bad", **fields},
        )
        assert response.status_code == code, response.text
    item = await create(env, engine_id=str(env["engine_id"]))
    async with env["factory"].begin() as db:
        session = await db.get(LiveSession, UUID(item["id"]))
        assert (
            snapshot(env["settings"], session.engine_snapshot_encrypted).provider
            == "mock_asr"
        )
        config = await db.get(EngineConfig, env["engine_id"])
        config.provider = "invalid"
        config.enabled = False
    await start(env, item["id"])
    assert (
        await env["client"].post(
            "/api/live-sessions", headers=env["headers"], json={"title": "no engine"}
        )
    ).status_code == 503


async def test_restart_failure_keeps_confirmed_text_and_is_idempotent(
    live_env, pending_finalize
):
    env = live_env
    item = await create(env)
    sid = UUID(item["id"])
    await start(env, sid)
    async with env["factory"].begin() as db:
        session = await db.get(LiveSession, sid)
        tid = session.transcript_id
        db.add(
            Segment(transcript_id=tid, seq=1, start_ms=0, end_ms=1000, text="已确认")
        )
    await env["client"].post(f"/api/live-sessions/{sid}/stop", headers=env["headers"])
    async with env["factory"]() as db:
        await recover_active(db.bind, env["redis"])
        await recover_active(db.bind, env["redis"])
    async with env["factory"].begin() as db:
        session = await db.get(LiveSession, sid)
        assert (
            session.status == "failed"
            and session.capture_token_hash is None
            and session.ended_at
        )
        assert (await db.get(Transcript, tid)).status == "failed"
        assert (await db.scalars(select(Segment))).one().text == "已确认"
        job = (await db.scalars(select(Job))).one()
        assert job.status == "failed" and job.error == "GATEWAY_RESTARTED"
        assert not await fail_session(db, env["redis"], sid, "ANOTHER")
    for action in ("start", "stop", "rotate-capture-token"):
        assert (
            await env["client"].post(
                f"/api/live-sessions/{sid}/{action}", headers=env["headers"]
            )
        ).status_code == 409


async def test_redis_start_failure_rolls_back_transcript_and_token(
    live_env, monkeypatch
):
    env = live_env
    item = await create(env)
    sid = UUID(item["id"])

    def unavailable(*args, **kwargs):
        raise RedisConnectionError("redis-private-password")

    with monkeypatch.context() as patch:
        patch.setattr(env["redis"], "pipeline", unavailable)
        response = await env["client"].post(
            f"/api/live-sessions/{sid}/start", headers=env["headers"]
        )
    assert (
        response.status_code == 503
        and response.json()["code"] == "LIVE_BACKEND_UNAVAILABLE"
    )
    assert "redis-private-password" not in response.text
    async with env["factory"]() as db:
        session = await db.get(LiveSession, sid)
        assert (
            session.status == "idle"
            and session.capture_token_hash is None
            and session.transcript_id is None
        )
        assert await db.scalar(select(func.count()).select_from(Transcript)) == 0
    await start(env, sid)
    # Losing Redis must not keep a failed capture occupying the global slot.
    with monkeypatch.context() as patch:
        patch.setattr(env["redis"], "pipeline", unavailable)
        async with env["factory"].begin() as db:
            assert await fail_session(db, env["redis"], sid, "CAPTURE_DISCONNECTED")
    async with env["factory"]() as db:
        assert (await db.get(LiveSession, sid)).status == "failed"
