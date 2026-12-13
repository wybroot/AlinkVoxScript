from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from sqlalchemy import func, select

from app.models import (
    AuditLog,
    File,
    FileReference,
    Folder,
    Job,
    LiveSession,
    Segment,
    Speaker,
    Transcript,
    UsageRecord,
)
from app.services.live.finalize import finalize
from app.services.media import probe
from tests.test_jobs import jobs_env as jobs_env  # noqa: F401
from tests.test_live_capture import begin, capture, eventually
from tests.test_live_capture import capture_env as capture_env  # noqa: F401
from tests.test_live_pipeline import message
from tests.test_live_sessions import create, start
from tests.test_live_sessions import live_env as live_env  # noqa: F401
from tests.test_live_vad import LabelDetector
from tests.test_live_viewer import join, viewer
from tests.test_transcription_pipeline import pipeline as pipeline  # noqa: F401

pytestmark = pytest.mark.integration


async def test_agent_archive(capture_env, monkeypatch):
    import asyncio
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).parents[2] / "agent"))
    from capture import capture as send_audio
    from devices import command

    env = capture_env
    sid = UUID((await create(env, save_audio=True))["id"])
    token = (await start(env, sid))["capture_token"]
    args = command("lavfi", "sine=duration=1.25:sample_rate=48000")
    await asyncio.wait_for(send_audio(env["ws_base"] + str(sid), token, args), 10)
    await eventually(lambda: sid not in env["manager"].states)
    async with env["factory"]() as db:
        session = await db.get(LiveSession, sid)
        assert session.status == "ended" and session.source_type == "agent"
        transcript = await db.get(Transcript, session.transcript_id)
        assert transcript.duration_ms == 1250 and transcript.audio_saved


@pytest.mark.parametrize(
    "save,mode", [(True, "off"), (False, "off"), (True, "ok"), (True, "error")]
)
async def test_tail_archive_replay_and_idempotent_usage(
    capture_env, save, mode, monkeypatch
):
    from app.core.errors import AppError, ErrorCode
    from app.services import diarization

    env = capture_env

    async def detect(settings, path):
        assert path.read_bytes()[:4] == b"RIFF"
        if mode == "error":
            raise AppError(ErrorCode.ENGINE_UNAVAILABLE, "分离失败")
        return [(0, 810, "person")]

    inference = AsyncMock(side_effect=detect)
    monkeypatch.setattr(diarization, "detect", inference)
    monkeypatch.setattr("app.services.live.sessions.config_path", lambda cfg: None)
    async with env["factory"].begin() as db:
        folder = Folder(owner_id=env["owner"], name="会议")
        db.add(folder)
        await db.flush()
        fid = folder.id
    sid = UUID(
        (await create(env, save_audio=save, diarize=mode != "off", folder_id=str(fid)))[
            "id"
        ]
    )
    folders = await env["client"].get("/api/folders", headers=env["headers"])
    assert folders.json() == [{"id": str(fid), "name": "会议", "children": []}]
    token = (await start(env, sid))["capture_token"]
    async with capture(env, sid, token) as ws, viewer(env, sid) as audience:
        await join(audience)
        await begin(ws)
        state = env["manager"].states[sid]
        state.segmenter.detector = LabelDetector()
        await ws.send(b"\1\0" * 12960)
        await eventually(lambda: state.pcm.received_samples == 12960)
        assert bool(state.recording) == save
        scratch = state.recording.source if save else None
        await ws.send('{"type":"stop"}')
        final = await message(audience)
        assert final["type"] == "seg_final" and final["end_ms"] == 810
        assert not final.get("speaker_id")
        assert (await message(audience))["type"] == "session_ended"
        await eventually(lambda: sid not in env["manager"].states)
        assert not scratch or not scratch.exists()
    await finalize(env["manager"], sid, state)
    async with env["factory"]() as db:
        item = await db.get(LiveSession, sid)
        transcript = await db.get(Transcript, item.transcript_id)
        assert item.status == "ended" and not item.capture_token_hash and item.ended_at
        assert transcript.status == "done" and transcript.folder_id == fid
        assert transcript.audio_saved == save and transcript.duration_ms == 810
        assert transcript.char_count == len(final["text"])
        assert inference.await_count == int(mode != "off")
        speaker = await db.scalar(
            select(Speaker).join(Segment, Segment.speaker_id == Speaker.id)
        )
        assert (speaker.label if speaker else None) == (
            "speaker_1" if mode == "ok" else None
        )
        failed = await db.scalar(
            select(AuditLog).where(AuditLog.action == "live.diarization_failed")
        )
        assert bool(failed) == (mode == "error")
        usage = (await db.scalars(select(UsageRecord))).one()
        assert usage.kind == "live" and usage.audio_ms == 810
        job = (await db.scalars(select(Job))).one()
        assert job.status == "done" and job.progress == 100 and job.finished_at
        file = await db.scalar(select(File))
        if save:
            assert (
                file.kind == "live_recording"
                and file.expires_at == transcript.audio_expires_at
            )
            ref = (await db.scalars(select(FileReference))).one()
            assert ref.live_session_id == sid and ref.transcript_id == transcript.id
            media = await probe(env["stores"]["local"].path(file.object_key))
            assert media["streams"][0]["codec_name"] == "aac"
            assert abs(float(media["format"]["duration"]) - 0.81) < 0.1
        else:
            assert file is None
    result = await env["client"].get(
        f"/api/transcripts/{item.transcript_id}/audio", headers=env["headers"]
    )
    assert result.status_code == (302 if save else 410)
    assert result.headers.get("location") or result.json()["code"] == "FILE_EXPIRED"


async def test_no_connection_releases_slot_and_no_phantom_recording(live_env):
    env = live_env
    sid = UUID((await create(env))["id"])
    await start(env, sid)
    active = (
        await env["client"].get("/api/transcripts", headers=env["headers"])
    ).json()["items"][0]
    assert active["active_session_id"] == str(sid)
    response = await env["client"].post(
        f"/api/live-sessions/{sid}/stop", headers=env["headers"]
    )
    assert response.status_code == 202
    await eventually(lambda: sid not in env["manager"].states)
    async with env["factory"]() as db:
        assert (await db.get(LiveSession, sid)).status == "ended"
        assert not (await db.scalar(select(Transcript))).audio_saved
    api = env["client"]
    link = "/api/transcripts/" + active["id"]
    assert (await api.get(link, headers=env["headers"])).json()[
        "active_session_id"
    ] is None
    assert (await api.delete(link, headers=env["headers"])).status_code == 204
    for suffix in ["", "/segments"]:
        assert (
            await api.get(f"/api/live-sessions/{sid}" + suffix, headers=env["headers"])
        ).status_code == 404
    await start(env, (await create(env))["id"])


async def test_encoding_failure_preserves_final_and_cleans_audio(
    capture_env, monkeypatch
):
    env = capture_env
    sid = UUID((await create(env))["id"])
    token = (await start(env, sid))["capture_token"]
    monkeypatch.setattr(
        "app.services.live.finalize.playback",
        AsyncMock(side_effect=OSError("private-path")),
    )
    async with capture(env, sid, token) as ws:
        await begin(ws)
        state = env["manager"].states[sid]
        state.segmenter.detector = LabelDetector()
        await ws.send(b"\1\0" * 16000)
        await eventually(lambda: state.pcm.received_samples == 16000)
        path = state.recording.source
        await ws.send('{"type":"stop"}')
        await eventually(lambda: sid not in env["manager"].states)
        assert not path.exists()
    async with env["factory"]() as db:
        assert (await db.get(LiveSession, sid)).status == "failed"
        assert (await db.scalar(select(Job))).error == "LIVE_FINALIZE_FAILED"
        assert await db.scalar(select(func.count()).select_from(Segment)) == 1
        assert await db.scalar(select(File)) is None
        assert await db.scalar(select(UsageRecord)) is None
