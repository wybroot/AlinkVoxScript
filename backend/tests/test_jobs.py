import asyncio
import hashlib
import io
import threading
import time
import wave
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from celery.contrib.testing.worker import start_worker
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, ErrorCode
from app.models import File, FileReference, Job, Transcript, User
from app.services.asr.base import AudioRef, TranscriptResult
from app.services.asr.registry import build_engine
from app.services.job_media import normalized_original
from app.services.jobs import FatalJobError, JobCanceled, Jobs, RetryJob
from app.services.media import probe
from app.services.storage.blob import create_stores
from app.services.storage.service import StorageService
from app.workers.celery_app import create_celery, register_job_task
from app.workers.runner import JobContext, run_job
from tests.utils.pcm import make_speech_like

pytestmark = pytest.mark.integration
PASSWORD = "job-test-password-456"


@pytest.fixture
async def jobs_env(
    auth_env: dict[str, Any], isolated_database: str, tmp_path: Path
) -> dict[str, Any]:
    env = auth_env
    settings = env["settings"].model_copy(
        update={
            "database_url": SecretStr(isolated_database),
            "storage_backend": "local",
            "storage_dir": tmp_path,
            "storage_capacity_dir": None,
        }
    )
    env["settings"], env["stores"] = settings, create_stores(settings)
    token = (
        await env["client"].post(
            "/api/auth/login",
            json={"username": env["username"], "password": "test-password-123"},
        )
    ).json()
    env["headers"] = {"Authorization": "Bearer " + token["access_token"]}
    assert (
        await env["client"].post(
            "/api/auth/change-password",
            headers=env["headers"],
            json={"old_password": "test-password-123", "new_password": PASSWORD},
        )
    ).status_code == 204
    return env


async def make_job(
    env: dict[str, Any], *, data: bytes | None = None, kind: str = "transcribe"
) -> tuple[UUID, UUID, UUID | None]:
    async with env["factory"].begin() as db:
        transcript = Transcript(
            owner_id=env["owner"], title="Job fixture", source_type="upload"
        )
        db.add(transcript)
        await db.flush()
        job = await Jobs(db).create(kind, transcript.id)
        file_id = None
        if data is not None:
            storage = StorageService(db, env["stores"], env["settings"])
            receipt = await storage.init_upload(
                env["owner"],
                filename="sample.wav",
                size_bytes=len(data),
                sha256=hashlib.sha256(data).hexdigest(),
                content_type="audio/wav",
            )

            async def stream() -> AsyncIterator[bytes]:
                yield data

            await storage.proxy_upload(env["owner"], receipt["upload_id"], stream())
            file_id = await storage.complete_upload(env["owner"], receipt["upload_id"])
            await storage.bind_upload(env["owner"], file_id, transcript.id)
        return job.id, transcript.id, file_id


def wav_data() -> bytes:
    with io.BytesIO() as buffer:
        with wave.open(buffer, "wb") as output:
            output.setnchannels(2)
            output.setsampwidth(2)
            output.setframerate(44100)
            output.writeframes(b"\0\0\0\0" * 4410)
        return buffer.getvalue()


async def state(env: dict[str, Any], job_id: UUID) -> dict[str, Any]:
    response = await env["client"].get(
        "/api/jobs/" + str(job_id), headers=env["headers"]
    )
    assert response.status_code == 200, response.text
    return response.json()


async def wait_state(
    env: dict[str, Any], job_id: UUID, expected: str
) -> dict[str, Any]:
    until = time.monotonic() + 20
    while time.monotonic() < until:
        result = await state(env, job_id)
        if result["status"] == expected:
            return result
        await asyncio.sleep(0.1)
    raise AssertionError(f"Job did not reach {expected}: {result}")


@pytest.fixture
async def broker(jobs_env: dict[str, Any]) -> AsyncIterator[Any]:
    app = create_celery(jobs_env["settings"])
    prefix = "test-job-" + uuid4().hex + ":"
    app.conf.broker_transport_options = {
        **app.conf.broker_transport_options,
        "global_keyprefix": prefix,
        "polling_interval": 0.1,
    }
    app.conf.worker_enable_remote_control = False
    try:
        yield app
    finally:
        app.close()
        redis = jobs_env["redis"]
        keys = [key async for key in redis.scan_iter(match=prefix + "*")]
        if keys:
            await redis.delete(*keys)


async def test_real_worker_normalizes_managed_original_and_reports_done(
    jobs_env: dict[str, Any], broker: Any
) -> None:
    env = jobs_env
    job_id, transcript_id, file_id = await make_job(env, data=wav_data())
    paths: list[Path] = []

    async def handler(ctx: JobContext) -> None:
        assert ctx.ref_id == transcript_id
        async with AsyncSession(ctx.engine) as db:
            storage = StorageService(db, env["stores"], ctx.settings)
            async with normalized_original(storage, env["owner"], ctx.ref_id) as wav:
                paths.append(wav)
                stream = (await probe(wav))["streams"][0]
                assert (
                    stream["sample_rate"],
                    stream["channels"],
                    stream["codec_name"],
                ) == ("16000", 1, "pcm_s16le")
                await ctx.checkpoint(70)
                await ctx.checkpoint(20)  # Progress cannot move backwards.

    task = register_job_task(
        broker, env["settings"], "test.normalize." + uuid4().hex, handler
    )
    assert task.retry_backoff == 60 and task.max_retries == 1
    worker = start_worker(
        broker, pool="solo", perform_ping_check=False, shutdown_timeout=10
    )
    await asyncio.to_thread(worker.__enter__)
    try:
        task.apply_async(args=[str(job_id)], task_id=str(job_id))
        result = await wait_state(env, job_id, "done")
        assert result["progress"] == 100 and result["error"] is None
        assert result["started_at"] and result["finished_at"] and "worker" not in result
    finally:
        await asyncio.to_thread(worker.__exit__, None, None, None)
    assert paths and all(not path.exists() for path in paths)
    assert not list((env["settings"].storage_dir / "tmp").glob("job-source-*"))
    async with env["factory"]() as db:
        assert (await db.get(Transcript, transcript_id)).status == "done"
        assert (await db.get(File, file_id)).status == "ready"


async def test_real_worker_managed_original_to_mock_asr(
    jobs_env: dict[str, Any], broker: Any
) -> None:
    env = jobs_env
    with io.BytesIO() as buffer:
        with wave.open(buffer, "wb") as output:
            output.setparams((1, 2, 16000, 0, "NONE", "NONE"))
            output.writeframes(make_speech_like(1500))
        job_id, _, _ = await make_job(env, data=buffer.getvalue())
    results: list[TranscriptResult] = []
    paths: list[Path] = []
    adapter = build_engine("mock_asr", {}, env["settings"])

    async def handler(ctx: JobContext) -> None:
        async with AsyncSession(ctx.engine) as db:
            storage = StorageService(db, env["stores"], ctx.settings)
            async with normalized_original(storage, env["owner"], ctx.ref_id) as wav:
                paths.append(wav)
                await ctx.checkpoint(20)
                results.append(await adapter.transcribe(AudioRef(wav), language="zh"))
                await ctx.checkpoint(90)

    task = register_job_task(
        broker, env["settings"], "test.mock-asr." + uuid4().hex, handler
    )
    worker = start_worker(
        broker, pool="solo", perform_ping_check=False, shutdown_timeout=10
    )
    await asyncio.to_thread(worker.__enter__)
    try:
        task.apply_async(args=[str(job_id)], task_id=str(job_id))
        assert (await wait_state(env, job_id, "done"))["progress"] == 100
    finally:
        await asyncio.to_thread(worker.__exit__, None, None, None)
    assert len(results) == 1 and results[0].duration_ms == 1500
    assert [(s.start_ms, s.end_ms) for s in results[0].segments] == [
        (0, 1000),
        (1000, 1500),
    ]
    assert results[0].text == "今天讨论转写系统。" * 2
    assert paths and all(not path.exists() for path in paths)


async def test_real_broker_retry_once_exhausts_or_recovers(
    jobs_env: dict[str, Any], broker: Any
) -> None:
    env = jobs_env
    calls: dict[UUID, int] = {}
    failed, _, _ = await make_job(env)
    recovered, _, _ = await make_job(env)

    async def handler(ctx: JobContext) -> None:
        calls[ctx.job_id] = calls.get(ctx.job_id, 0) + 1
        await ctx.checkpoint(25)
        if ctx.job_id == failed or calls[ctx.job_id] == 1:
            raise AppError(ErrorCode.ENGINE_UNAVAILABLE, "hidden-engine-secret")

    task = register_job_task(
        broker, env["settings"], "test.retry." + uuid4().hex, handler, retry_delay=1
    )
    worker = start_worker(
        broker, pool="solo", perform_ping_check=False, shutdown_timeout=10
    )
    await asyncio.to_thread(worker.__enter__)
    try:
        for job_id in (failed, recovered):
            task.apply_async(args=[str(job_id)], task_id=str(job_id))
        result = await wait_state(env, failed, "failed")
        assert result[
            "error"
        ] == "ENGINE_UNAVAILABLE" and "hidden-engine-secret" not in str(result)
        assert (await wait_state(env, recovered, "done"))["progress"] == 100
        assert calls == {failed: 2, recovered: 2}
        logs = await env["client"].get(
            "/api/admin/audit-logs",
            headers=env["headers"],
            params={"action": "job.failed"},
        )
        assert logs.json()["total"] == 1
        entry = logs.json()["items"][0]
        assert entry["target_id"] == str(failed)
        assert entry["detail"] == {"type": "transcribe", "error": "ENGINE_UNAVAILABLE"}
        assert "hidden-engine-secret" not in logs.text
    finally:
        await asyncio.to_thread(worker.__exit__, None, None, None)


async def test_decode_failure_is_terminal_without_retry(
    jobs_env: dict[str, Any],
) -> None:
    env = jobs_env
    job_id, transcript_id, _ = await make_job(env, data=b"corrupt original")

    async def handler(ctx: JobContext) -> None:
        async with AsyncSession(ctx.engine) as db:
            async with normalized_original(
                StorageService(db, env["stores"], ctx.settings),
                env["owner"],
                ctx.ref_id,
            ):
                raise AssertionError("Corrupt media must not enter ASR")

    await run_job(env["settings"], job_id, handler, attempt=0, hostname="test-worker")
    result = await state(env, job_id)
    assert result["status"] == "failed" and result["error"] == "MEDIA_DECODE_FAILED"
    assert list((env["settings"].storage_dir / "tmp").glob("normalized-*/.failed"))
    async with env["factory"]() as db:
        assert (await db.get(Transcript, transcript_id)).status == "failed"


async def test_cancel_queued_and_running_cannot_be_overwritten(
    jobs_env: dict[str, Any],
) -> None:
    env, client = jobs_env, jobs_env["client"]
    queued, _, _ = await make_job(env)
    running, _, _ = await make_job(env)

    async def forbidden(ctx: JobContext) -> None:
        raise AssertionError("Canceled job cannot start")

    url = "/api/jobs/" + str(queued) + "/cancel"
    assert (await client.post(url, headers=env["headers"])).json()[
        "status"
    ] == "canceled"
    assert (await client.post(url, headers=env["headers"])).status_code == 409
    await run_job(env["settings"], queued, forbidden, attempt=0, hostname="worker")
    canceled = threading.Event()

    async def long_running(ctx: JobContext) -> None:
        try:
            await ctx.checkpoint(60)
            await asyncio.sleep(30)
        finally:
            canceled.set()

    task = asyncio.create_task(
        run_job(env["settings"], running, long_running, attempt=0, hostname="worker")
    )
    await wait_state(env, running, "running")
    assert (
        await client.post(
            "/api/jobs/" + str(running) + "/cancel", headers=env["headers"]
        )
    ).status_code == 200
    await asyncio.wait_for(task, timeout=5)
    assert canceled.is_set() and (await state(env, running))["status"] == "canceled"
    async with env["factory"].begin() as db:
        assert await Jobs(db).finish(running, "stale-worker", "done") is False


async def test_duplicate_delivery_lock_and_crash_redelivery(
    jobs_env: dict[str, Any],
) -> None:
    env = jobs_env
    job_id, _, _ = await make_job(env)
    started, release = asyncio.Event(), asyncio.Event()
    calls = 0

    async def handler(ctx: JobContext) -> None:
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()

    first = asyncio.create_task(
        run_job(env["settings"], job_id, handler, attempt=0, hostname="one")
    )
    await asyncio.wait_for(started.wait(), timeout=5)
    await run_job(env["settings"], job_id, handler, attempt=0, hostname="two")
    assert calls == 1
    release.set()
    await first
    await run_job(
        env["settings"], job_id, handler, attempt=0, hostname="duplicate-done"
    )
    assert calls == 1
    resumed, _, _ = await make_job(env)
    async with env["factory"].begin() as db:
        await Jobs(db).claim(resumed, "crashed-worker")
    await run_job(env["settings"], resumed, handler, attempt=0, hostname="resumed")
    assert calls == 2 and (await state(env, resumed))["status"] == "done"


async def test_job_access_and_cancellation_guards(jobs_env: dict[str, Any]) -> None:
    env, client = jobs_env, jobs_env["client"]
    job_id, transcript_id, _ = await make_job(env)
    for method, url in [
        ("GET", "/api/jobs/" + str(job_id)),
        ("POST", "/api/jobs/" + str(job_id) + "/cancel"),
    ]:
        assert (await client.request(method, url)).status_code == 401
    async with env["factory"].begin() as db:
        owner = await db.get(User, env["owner"])
        other = User(
            username="job-other",
            display_name="Other",
            password_hash=owner.password_hash,
        )
        db.add(other)
    token = (
        await client.post(
            "/api/auth/login", json={"username": "job-other", "password": PASSWORD}
        )
    ).json()
    headers = {"Authorization": "Bearer " + token["access_token"]}
    for method, url in [
        ("GET", "/api/jobs/" + str(job_id)),
        ("POST", "/api/jobs/" + str(job_id) + "/cancel"),
    ]:
        assert (await client.request(method, url, headers=headers)).json()[
            "code"
        ] == "MUST_CHANGE_PASSWORD"
    assert (
        await client.post(
            "/api/auth/change-password",
            headers=headers,
            json={"old_password": PASSWORD, "new_password": PASSWORD + "new"},
        )
    ).status_code == 204
    for method, url in [
        ("GET", "/api/jobs/" + str(job_id)),
        ("POST", "/api/jobs/" + str(job_id) + "/cancel"),
    ]:
        assert (await client.request(method, url, headers=headers)).status_code == 404
    assert (
        await client.get("/api/jobs/" + str(uuid4()), headers=env["headers"])
    ).status_code == 404
    hidden, _, _ = await make_job(env, kind="cleanup")
    assert (
        await client.get("/api/jobs/" + str(hidden), headers=env["headers"])
    ).status_code == 404
    async with env["factory"].begin() as db:
        (await db.get(Transcript, transcript_id)).deleted_at = datetime.now(UTC)
    assert (
        await client.get("/api/jobs/" + str(job_id), headers=env["headers"])
    ).status_code == 404
    assert (
        await client.get("/api/jobs/not-a-uuid", headers=env["headers"])
    ).status_code == 422


@pytest.mark.parametrize(
    "damage,code",
    [
        ("expired", "FILE_EXPIRED"),
        ("missing", "FILE_EXPIRED"),
        ("large", "MEDIA_DECODE_FAILED"),
        ("hash", "MEDIA_DECODE_FAILED"),
    ],
)
async def test_managed_source_expiry_missing_and_corruption(
    jobs_env: dict[str, Any], damage: str, code: str
) -> None:
    env = jobs_env
    _, transcript_id, file_id = await make_job(env, data=wav_data())
    async with env["factory"].begin() as db:
        record = await db.get(File, file_id)
        if damage == "expired":
            reference = await db.scalar(
                select(FileReference).where(FileReference.file_id == file_id)
            )
            reference.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        elif damage == "missing":
            await env["stores"]["local"].delete(record.object_key)
        else:
            env["stores"]["local"].path(record.object_key).write_bytes(
                b"x" * (record.size_bytes + (1 if damage == "large" else 0))
            )
    async with env["factory"]() as db:
        with pytest.raises(FatalJobError) as error:
            async with normalized_original(
                StorageService(db, env["stores"], env["settings"]),
                env["owner"],
                transcript_id,
            ):
                raise AssertionError("Invalid source accepted")
        assert error.value.code == code


async def test_downstream_failure_preserves_failed_wav_and_error_type(
    jobs_env: dict[str, Any],
) -> None:
    env = jobs_env
    _, transcript_id, _ = await make_job(env, data=wav_data())
    async with env["factory"]() as db:
        with pytest.raises(AppError) as error:
            async with normalized_original(
                StorageService(db, env["stores"], env["settings"]),
                env["owner"],
                transcript_id,
            ) as wav:
                raise AppError(ErrorCode.ENGINE_UNAVAILABLE, "hidden")
        assert error.value.code == ErrorCode.ENGINE_UNAVAILABLE and wav.exists()
        assert wav.parent.joinpath(".failed").exists()


async def test_safe_unknown_error_and_context_guards(jobs_env: dict[str, Any]) -> None:
    env = jobs_env
    job_id, _, _ = await make_job(env)

    async def fails(ctx: JobContext) -> None:
        with pytest.raises(ValueError):
            await ctx.checkpoint(100)
        raise RuntimeError("hidden-database-password")

    with pytest.raises(RetryJob) as error:
        await run_job(env["settings"], job_id, fails, attempt=0, hostname="worker")
    assert str(error.value) == "INTERNAL_ERROR"
    await run_job(env["settings"], job_id, fails, attempt=1, hostname="worker")
    assert (await state(env, job_id))["error"] == "INTERNAL_ERROR"
    async with env["factory"]() as db:
        job = await db.get(Job, job_id)
        context = JobContext(
            job.id, job.ref_id, job.type, "old-worker", db.bind, env["settings"]
        )
        with pytest.raises(JobCanceled):
            await context.checkpoint()
