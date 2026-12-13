import asyncio
import hashlib
import io
import wave
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy import func, select

from app.core.errors import AppError, ErrorCode
from app.models import (
    EngineConfig,
    File,
    Job,
    Segment,
    Speaker,
    Transcript,
    UsageRecord,
)
from app.services.dispatch import dispatch_once, try_publish
from app.services.engines import decrypt, encrypt, seed_default, snapshot
from app.services.jobs import RetryJob
from app.services.storage.service import StorageService
from app.workers.runner import run_job
from app.workers.transcribe import transcribe
from tests.test_jobs import broker as broker  # noqa: F401
from tests.test_jobs import jobs_env as jobs_env  # noqa: F401
from tests.utils.pcm import make_speech_like

pytestmark = pytest.mark.integration


def speech(milliseconds: int = 2500) -> bytes:
    with io.BytesIO() as buffer:
        with wave.open(buffer, "wb") as out:
            out.setparams((1, 2, 16000, 0, "NONE", "NONE"))
            out.writeframes(make_speech_like(milliseconds))
        return buffer.getvalue()


@pytest.fixture
async def pipeline(jobs_env: dict[str, Any]) -> dict[str, Any]:
    env = jobs_env
    env["settings"] = env["settings"].model_copy(
        update={"fernet_key": SecretStr(Fernet.generate_key().decode())}
    )
    env["app"].state.settings = env["settings"]
    env["app"].state.blob_stores = env["stores"]
    published: list[UUID] = []

    async def publish(job_id: UUID) -> None:
        # Publishing may only happen after the transaction is visible.
        async with env["factory"]() as db:
            assert await db.get(Job, job_id) is not None
        published.append(job_id)

    env["app"].state.publish_job = publish
    env["published"] = published
    async with env["factory"].begin() as db:
        record = await seed_default(db, env["settings"], "mock_asr", {})
        env["engine_id"] = record.id
    return env


async def original(env: dict[str, Any], data: bytes | None = None) -> UUID:
    data = data if data is not None else speech()
    async with env["factory"].begin() as db:
        storage = StorageService(db, env["stores"], env["settings"])
        receipt = await storage.init_upload(
            env["owner"],
            filename="speech.wav",
            size_bytes=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
            content_type="audio/wav",
        )

        async def chunks():
            yield data

        await storage.proxy_upload(env["owner"], receipt["upload_id"], chunks())
        return await storage.complete_upload(env["owner"], receipt["upload_id"])


async def create(env: dict[str, Any], **fields: Any) -> tuple[UUID, UUID]:
    response = await env["client"].post(
        "/api/transcripts",
        headers=env["headers"],
        json={"file_id": str(await original(env)), "title": "流水线验收", **fields},
    )
    assert response.status_code == 202, response.text
    return UUID(response.json()["job_id"]), UUID(response.json()["transcript_id"])


async def run(env: dict[str, Any], job_id: UUID, attempt: int = 0) -> None:
    await run_job(
        env["settings"], job_id, transcribe, attempt=attempt, hostname="pipeline-test"
    )


async def test_pipeline_atomic_results_playback_snapshot_and_redelivery(pipeline):
    env = pipeline
    job_id, tid = await create(env)
    assert env["published"] == [job_id]
    async with env["factory"].begin() as db:
        config = await db.get(EngineConfig, env["engine_id"])
        # A later reconfiguration cannot change the job's frozen engine settings.
        config.provider = "unknown"
        config.config_encrypted = "corrupt"
        assert (
            snapshot(
                env["settings"], (await db.get(Job, job_id)).engine_snapshot_encrypted
            ).provider
            == "mock_asr"
        )
        old_speaker = Speaker(transcript_id=tid, label="old")
        db.add(old_speaker)
        await db.flush()
        db.add(
            Segment(
                transcript_id=tid,
                seq=99,
                start_ms=0,
                end_ms=100,
                text="partial",
                speaker_id=old_speaker.id,
            )
        )
    await run(env, job_id)
    await run(env, job_id)  # A lost acknowledgment cannot bill or write twice.
    async with env["factory"]() as db:
        job, record = await db.get(Job, job_id), await db.get(Transcript, tid)
        assert job.status == "done" and job.progress == 100
        assert record.status == "done" and record.duration_ms == 2500
        segments = (
            await db.scalars(
                select(Segment)
                .where(Segment.transcript_id == tid)
                .order_by(Segment.seq)
            )
        ).all()
        assert [s.seq for s in segments] == [1, 2, 3]
        assert [(s.start_ms, s.end_ms) for s in segments] == [
            (0, 1000),
            (1000, 2000),
            (2000, 2500),
        ]
        assert record.char_count == len("".join(s.text for s in segments))
        assert not (await db.scalars(select(Speaker))).all()
        usage = (await db.scalars(select(UsageRecord))).one()
        assert usage.audio_ms == 2500 and usage.engine_id == env["engine_id"]
        files = (
            await db.scalars(select(File).where(File.kind == "playback_audio"))
        ).all()
        assert (
            len(files) == 1 and files[0].status == "ready" and record.audio_expires_at
        )
    assert not list((env["settings"].storage_dir / "tmp").glob("normalized-*"))
    assert not list((env["settings"].storage_dir / "tmp").glob("transcribe-playback-*"))


async def test_two_speakers(pipeline, tmp_path, monkeypatch):
    from app.services import diarization

    pipeline["settings"].whisper_model_dir = tmp_path
    (tmp_path / "pyannote").mkdir()
    (tmp_path / "pyannote/config.yaml").touch()

    async def turns(settings, wav):
        assert wav.is_file()
        return [(0, 900, "A"), (900, 2050, "B"), (2050, 2500, "A")]

    monkeypatch.setattr(diarization, "detect", turns)
    job, tid = await create(pipeline, diarize=True)
    await run(pipeline, job)
    await run(pipeline, job)
    async with pipeline["factory"]() as db:
        query = (
            select(Speaker.label)
            .select_from(Segment)
            .join(Speaker)
            .where(Segment.transcript_id == tid)
            .order_by(Segment.seq)
        )
        assert list(await db.scalars(query)) == ["speaker_1", "speaker_2", "speaker_1"]


async def test_creation_validation_and_consumable_upload(pipeline, tmp_path):
    env = pipeline
    env["settings"].whisper_model_dir = tmp_path
    fid = await original(env)
    url = "/api/transcripts"
    assert (
        await env["client"].post(url, json={"file_id": str(fid)})
    ).status_code == 401
    for fields, status in [
        ({"diarize": True}, 503),
        ({"folder_id": str(uuid4())}, 404),
        ({"language": "bad-language"}, 422),
        ({"title": "x\nprivate"}, 422),
        ({"file_id": str(uuid4())}, 409),
    ]:
        response = await env["client"].post(
            url, headers=env["headers"], json={"file_id": str(fid), **fields}
        )
        assert response.status_code == status, response.text
    for expected in (202, 409):
        response = await env["client"].post(
            url, headers=env["headers"], json={"file_id": str(fid)}
        )
        assert response.status_code == expected, response.text
    async with env["factory"]() as db:
        assert await db.scalar(select(func.count()).select_from(Transcript)) == 1
        assert await db.scalar(select(func.count()).select_from(Job)) == 1


async def test_no_engine_and_corrupted_configuration_fail_without_consuming(pipeline):
    env = pipeline
    fid = await original(env)
    async with env["factory"].begin() as db:
        (await db.get(EngineConfig, env["engine_id"])).enabled = False
    for corrupt in (False, True):
        if corrupt:
            async with env["factory"].begin() as db:
                config = await db.get(EngineConfig, env["engine_id"])
                config.enabled, config.config_encrypted = True, "bad-secret"
        response = await env["client"].post(
            "/api/transcripts", headers=env["headers"], json={"file_id": str(fid)}
        )
        assert (
            response.status_code == 503
            and response.json()["code"] == "ENGINE_UNAVAILABLE"
        )
    async with env["factory"]() as db:
        assert await db.scalar(select(func.count()).select_from(Transcript)) == 0


async def test_broker_failure_recovered_only_for_unstarted_jobs(pipeline):
    env = pipeline

    async def offline(job_id):
        raise OSError("private-broker-password")

    env["app"].state.publish_job = offline
    job_id, _ = await create(env)
    assert not await try_publish(job_id, offline)
    async with env["factory"]() as db:
        await dispatch_once(db.bind, offline)
        recovered = []

        async def publish(jid):
            recovered.append(jid)

        await dispatch_once(db.bind, publish)
        assert recovered == [job_id]
        async with env["factory"].begin() as session:
            (await session.get(Job, job_id)).started_at = datetime.now(UTC)
        await dispatch_once(db.bind, publish)
        assert recovered == [job_id]


async def test_retry_recovery_and_terminal_decode(pipeline):
    env = pipeline
    job_id, tid = await create(env)
    async with env["factory"].begin() as db:
        job = await db.get(Job, job_id)
        saved = job.engine_snapshot_encrypted
        job.engine_snapshot_encrypted = "corrupt"
    with pytest.raises(RetryJob):
        await run(env, job_id)
    async with env["factory"].begin() as db:
        job = await db.get(Job, job_id)
        assert job.status == "queued" and job.error == "ENGINE_UNAVAILABLE"
        job.engine_snapshot_encrypted = saved
    await run(env, job_id, attempt=1)
    async with env["factory"]() as db:
        assert (await db.get(Transcript, tid)).status == "done"
        assert await db.scalar(select(func.count()).select_from(UsageRecord)) == 1
    fid = await original(env, b"corrupt")
    response = await env["client"].post(
        "/api/transcripts", headers=env["headers"], json={"file_id": str(fid)}
    )
    failed = UUID(response.json()["job_id"])
    await run(env, failed)
    async with env["factory"]() as db:
        job = await db.get(Job, failed)
        assert job.status == "failed" and job.error == "MEDIA_DECODE_FAILED"
        assert await db.scalar(select(func.count()).select_from(UsageRecord)) == 1


async def test_progress_and_cancel_produces_no_segments_or_usage(pipeline):
    env = pipeline
    async with env["factory"].begin() as db:
        config = await db.get(EngineConfig, env["engine_id"])
        config.config_encrypted = encrypt(env["settings"], {"delay_seconds": 0.5})
    jid, tid = await create(env)
    task = asyncio.create_task(run(env, jid))
    try:
        for _ in range(80):
            await asyncio.sleep(0.05)
            async with env["factory"]() as db:
                progress = (await db.get(Job, jid)).progress
            if progress > 10:
                break
        assert 10 < progress < 100
        assert (
            await env["client"].post(f"/api/jobs/{jid}/cancel", headers=env["headers"])
        ).status_code == 200
        await asyncio.wait_for(task, 10)
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    async with env["factory"]() as db:
        assert (await db.get(Job, jid)).status == "canceled"
        assert (await db.get(Transcript, tid)).status == "failed"
        assert await db.scalar(select(func.count()).select_from(UsageRecord)) == 0
        assert await db.scalar(select(func.count()).select_from(Segment)) == 0
        assert not (
            await db.scalars(select(File).where(File.kind == "playback_audio"))
        ).all()


async def test_crypto_rejects_wrong_key_tampering_and_invalid_snapshot(settings):
    settings = settings.model_copy(
        update={"fernet_key": SecretStr(Fernet.generate_key().decode())}
    )
    value = encrypt(settings, {"token": "sensitive"})
    assert "sensitive" not in value and decrypt(settings, value) == {
        "token": "sensitive"
    }
    for config, blob in [
        (settings, value[:-3]),
        (settings.model_copy(update={"fernet_key": SecretStr("bad")}), value),
        (settings, encrypt(settings, {"unknown": 1})),
    ]:
        with pytest.raises(AppError) as failure:
            snapshot(config, blob)
        assert failure.value.code == ErrorCode.ENGINE_UNAVAILABLE


async def test_production_task_registered_and_executes_with_real_redis(
    pipeline, broker, monkeypatch
):
    from celery.contrib.testing.worker import start_worker

    from tests.test_jobs import wait_state

    env = pipeline
    jid, tid = await create(env)
    task = broker.tasks["app.workers.transcribe.file"]
    assert task.retry_backoff == 60 and task.max_retries == 1
    worker = start_worker(
        broker, pool="solo", perform_ping_check=False, shutdown_timeout=10
    )
    await asyncio.to_thread(worker.__enter__)
    try:
        from app.services.dispatch import publish_job
        from app.workers import celery_app as module

        create_celery = module.create_celery

        def isolated_publisher(settings):
            app = create_celery(settings)
            app.conf.broker_transport_options = dict(
                broker.conf.broker_transport_options
            )
            return app

        monkeypatch.setattr(module, "create_celery", isolated_publisher)
        await publish_job(jid, env["settings"])
        assert (await wait_state(env, jid, "done"))["progress"] == 100
    finally:
        await asyncio.to_thread(worker.__exit__, None, None, None)
    async with env["factory"]() as db:
        assert (await db.get(Transcript, tid)).status == "done"
        assert await db.scalar(select(func.count()).select_from(UsageRecord)) == 1


async def test_final_transaction_failure_rolls_back_usage_segments_and_playback(
    pipeline, monkeypatch
):
    from app.services.jobs import Jobs

    env = pipeline
    jid, tid = await create(env)
    finish = Jobs.finish
    failed = False

    async def fail_after_finish(self, *args, **kwargs):
        nonlocal failed
        changed = await finish(self, *args, **kwargs)
        if args[2] == "done" and not failed:
            failed = True
            raise AppError(ErrorCode.STORAGE_BACKEND_UNAVAILABLE, "private-detail")
        return changed

    monkeypatch.setattr(Jobs, "finish", fail_after_finish)
    with pytest.raises(RetryJob):
        await run(env, jid)
    async with env["factory"]() as db:
        assert (await db.get(Job, jid)).status == "queued"
        assert await db.scalar(select(func.count()).select_from(UsageRecord)) == 0
        assert await db.scalar(select(func.count()).select_from(Segment)) == 0
        assert not (
            await db.scalars(select(File).where(File.kind == "playback_audio"))
        ).all()
    await run(env, jid, attempt=1)
    async with env["factory"]() as db:
        assert (await db.get(Job, jid)).status == "done"
        assert (await db.get(Transcript, tid)).status == "done"
        assert await db.scalar(select(func.count()).select_from(UsageRecord)) == 1
        assert await db.scalar(select(func.count()).select_from(Segment)) == 3
