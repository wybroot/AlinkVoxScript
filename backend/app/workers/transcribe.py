"""Managed original -> ASR -> registered playback -> atomic segments/usage/done."""

import asyncio
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import delete, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models import Job, Segment, Speaker, Transcript, UsageRecord
from app.services import diarization
from app.services.asr.base import AudioRef
from app.services.asr.registry import build_engine
from app.services.engines import snapshot
from app.services.job_media import normalized_original
from app.services.jobs import FatalJobError, JobCanceled, Jobs
from app.services.media import playback
from app.services.storage.blob import create_stores
from app.services.storage.service import StorageService, file_chunks
from app.services.summary import automatic
from app.workers.runner import JobContext


async def guard(db: AsyncSession, ctx: JobContext) -> Job:
    job = await db.scalar(select(Job).where(Job.id == ctx.job_id).with_for_update())
    if job is None or job.status != "running" or job.worker != ctx.worker:
        raise JobCanceled
    return job


async def transcribe(ctx: JobContext) -> None:
    async with AsyncSession(ctx.engine, expire_on_commit=False) as db, db.begin():
        job = await guard(db, ctx)
        transcript = await db.get(Transcript, ctx.ref_id)
        if transcript is None or transcript.deleted_at is not None:
            raise FatalJobError("NOT_FOUND")
        config = snapshot(ctx.settings, job.engine_snapshot_encrypted)
        owner, language, diarize = (
            transcript.owner_id,
            transcript.language,
            transcript.diarize,
        )
        await db.execute(delete(Segment).where(Segment.transcript_id == ctx.ref_id))
        await db.execute(delete(Speaker).where(Speaker.transcript_id == ctx.ref_id))
    stores = create_stores(ctx.settings)
    loop = asyncio.get_running_loop()

    def progress(processed: int, total: int) -> None:
        asyncio.run_coroutine_threadsafe(
            ctx.checkpoint(10 + min(75, int(processed * 75 / max(1, total)))), loop
        ).result()

    async with AsyncSession(ctx.engine) as source_db:
        storage = StorageService(source_db, stores, ctx.settings)
        async with normalized_original(storage, owner, ctx.ref_id) as wav:
            await ctx.checkpoint(10)
            adapter = build_engine(config.provider, config.config, ctx.settings)
            result = await adapter.transcribe(
                AudioRef(wav, on_progress=progress), language=language
            )
            await ctx.checkpoint(85)
            labels: list[str | None] = [None] * len(result.segments)
            if diarize and result.segments:
                turns = await diarization.detect(ctx.settings, wav)
                labels = diarization.align(result.segments, turns)
                await ctx.checkpoint(88)
            with tempfile.TemporaryDirectory(
                prefix="transcribe-playback-", dir=ctx.settings.storage_dir / "tmp"
            ) as directory:
                output = Path(directory) / "playback.m4a"
                await playback(wav, output)
                await ctx.checkpoint(90)
                async with AsyncSession(ctx.engine) as db, db.begin():
                    storage = StorageService(db, stores, ctx.settings)
                    await storage.lock_owner(owner)
                    await guard(db, ctx)
                    record = await db.get(Transcript, ctx.ref_id)
                    if record is None or record.deleted_at is not None:
                        raise FatalJobError("NOT_FOUND")
                    with output.open("rb") as stream:
                        audio = await storage.register_product(
                            owner,
                            kind="playback_audio",
                            key=f"playback/{ctx.ref_id}.m4a",
                            stream=file_chunks(stream),
                            mime="audio/mp4",
                            transcript_id=ctx.ref_id,
                            duration_ms=result.duration_ms,
                        )
                    speakers = {
                        label: Speaker(transcript_id=ctx.ref_id, label=label)
                        for label in dict.fromkeys(labels)
                        if label
                    }
                    db.add_all(speakers.values())
                    await db.flush()
                    rows = [
                        dict(
                            transcript_id=ctx.ref_id,
                            seq=index + 1,
                            start_ms=s.start_ms,
                            end_ms=s.end_ms,
                            text=s.text,
                            confidence=s.confidence,
                            speaker_id=speakers[label].id if label else None,
                        )
                        for index, (s, label) in enumerate(
                            zip(result.segments, labels, strict=True)
                        )
                    ]
                    for offset in range(0, len(rows), 100):
                        await db.execute(insert(Segment), rows[offset : offset + 100])
                    record.duration_ms, record.char_count = (
                        result.duration_ms,
                        len(result.text),
                    )
                    record.audio_expires_at, record.updated_at = (
                        audio.expires_at,
                        datetime.now(UTC),
                    )
                    db.add(
                        UsageRecord(
                            user_id=owner,
                            kind="file",
                            audio_ms=result.duration_ms,
                            char_count=len(result.text),
                            engine_id=config.engine_id,
                        )
                    )
                    # Atomic completion prevents duplicate billing after a crash.
                    await Jobs(db).finish(ctx.job_id, ctx.worker, "done")
                    await automatic(db, ctx.settings, record)


def register(app: Any, settings: Settings) -> None:
    # Called by the Celery factory after it is created (imports remain acyclic).
    from app.workers.celery_app import register_job_task

    register_job_task(app, settings, "app.workers.transcribe.file", transcribe)
