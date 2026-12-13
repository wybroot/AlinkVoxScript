"""Finalize where the live decoder and its private WAV scratch reside."""

import asyncio
import tempfile
import wave
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID

import structlog
from redis.exceptions import RedisError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models import Job, Segment, Speaker, Transcript, UsageRecord
from app.services import diarization
from app.services.asr.base import run_blocking
from app.services.audit import record
from app.services.live.buffer import SAMPLE_RATE, PCMFrame
from app.services.live.events import publish
from app.services.live.sessions import cache_state, get_session
from app.services.media import playback
from app.services.storage.blob import create_stores
from app.services.storage.service import StorageService, file_chunks

if TYPE_CHECKING:
    from app.services.live.capture import CaptureManager, CaptureState


class Recording:
    def __init__(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="live-wav-")
        self.source = Path(self.tmp.name) / "audio.wav"
        self.writer = wave.open(str(self.source), "wb")
        self.writer.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "NONE"))

    async def append(self, frames: list[PCMFrame]) -> None:
        if frames:
            pcm = b"".join(frame.pcm for frame in frames)
            await run_blocking(lambda _: self.writer.writeframesraw(pcm))

    async def encode(self) -> Path:
        self.writer.close()
        output = self.source.with_suffix(".m4a")
        await playback(self.source, output)
        return output

    def close(self) -> None:
        try:
            self.writer.close()
        finally:
            self.tmp.cleanup()


async def flush(state: "CaptureState") -> None:
    async with state.feed_lock:
        tail = state.pcm.drain()
        if state.recording:
            await state.recording.append(tail)
        pipe = state.pipeline
        if pipe is None:
            return
        pipe.stopping = True
        if pipe.worker:
            await asyncio.wait_for(pipe.worker, 30)
        if state.retired:
            return
        cuts = await asyncio.to_thread(state.segmenter.feed, tail)
        cuts.extend(await asyncio.to_thread(state.segmenter.flush))
        for cut in cuts:
            await pipe.final(cut)


async def finalize(manager: "CaptureManager", sid: UUID, state: "CaptureState") -> None:
    async with AsyncSession(manager.engine) as db, db.begin():
        item = await get_session(db, sid, lock=True)
        if item.status != "ending":
            return
        job = await db.scalar(
            select(Job)
            .where(Job.ref_id == sid, Job.type == "live_finalize")
            .with_for_update()
        )
        if job is None or job.status != "queued":
            return
        job.status, job.started_at, job.worker = (
            "running",
            datetime.now(UTC),
            "live-gateway",
        )
        job_id, owner = job.id, item.host_id
        separate = item.diarize and item.save_audio
    await flush(state)
    if state.retired:
        return
    duration = state.pcm.received_samples * 1000 // SAMPLE_RATE
    output = await state.recording.encode() if state.recording and duration else None
    turns: list[diarization.Turn] | None = None
    if separate and output and state.recording:
        try:
            # Run inference outside the transaction while the private WAV exists.
            turns = await diarization.detect(manager.settings, state.recording.source)
        except AppError:
            structlog.get_logger().warning(
                "live.diarization_failed", session_id=str(sid)
            )
    if state.retired:
        return
    async with AsyncSession(manager.engine, expire_on_commit=False) as db, db.begin():
        storage = StorageService(db, create_stores(manager.settings), manager.settings)
        await storage.lock_owner(owner)
        item = await get_session(db, sid, lock=True)
        job = await db.get(Job, job_id, with_for_update=True)
        if item.status != "ending" or job is None or job.status != "running":
            return
        transcript = await db.get(Transcript, item.transcript_id, with_for_update=True)
        if transcript is None or transcript.deleted_at:
            raise ValueError("Missing live transcript")
        if output and item.save_audio:
            with output.open("rb") as stream:
                audio = await storage.register_product(
                    owner,
                    kind="live_recording",
                    key=f"live/{sid}/recording.m4a",
                    stream=file_chunks(stream),
                    mime="audio/mp4",
                    transcript_id=transcript.id,
                    live_session_id=sid,
                    duration_ms=duration,
                )
            transcript.audio_expires_at = audio.expires_at
            if separate and turns is None:
                record(
                    db,
                    "live.diarization_failed",
                    actor=owner,
                    target_type="live_session",
                    target=sid,
                )
            if turns:
                segments = tuple(
                    await db.scalars(
                        select(Segment)
                        .where(Segment.transcript_id == transcript.id)
                        .order_by(Segment.start_ms, Segment.seq)
                    )
                )
                labels = diarization.align(segments, turns)
                speakers = {
                    label: Speaker(transcript_id=transcript.id, label=label)
                    for label in dict.fromkeys(labels)
                    if label
                }
                db.add_all(speakers.values())
                await db.flush()
                for segment, label in zip(segments, labels, strict=True):
                    if label:
                        segment.speaker_id = speakers[label].id
                await db.flush()
        transcript.audio_saved = bool(output and item.save_audio)
        chars = (
            await db.scalar(
                select(func.sum(func.length(Segment.text))).where(
                    Segment.transcript_id == transcript.id
                )
            )
            or 0
        )
        now = datetime.now(UTC)
        transcript.duration_ms, transcript.char_count = duration, chars
        transcript.folder_id, transcript.status, transcript.updated_at = (
            item.folder_id,
            "done",
            now,
        )
        db.add(
            UsageRecord(
                user_id=owner,
                kind="live",
                audio_ms=duration,
                char_count=chars,
                engine_id=item.engine_id,
            )
        )
        from app.services.summary import automatic

        await automatic(db, manager.settings, transcript)
        item.status, item.ended_at, item.updated_at, item.capture_token_hash = (
            "ended",
            now,
            now,
            None,
        )
        job.status, job.progress, job.finished_at, job.updated_at = (
            "done",
            100,
            now,
            now,
        )
        record(db, "live.ended", actor=owner, target_type="live_session", target=sid)
    try:
        await cache_state(manager.redis, item)
        await publish(
            manager.redis,
            sid,
            {"type": "session_ended", "transcript_id": str(item.transcript_id)},
        )
    except (RedisError, AppError) as exc:
        structlog.get_logger().warning(
            "live_notification_failed", error_type=type(exc).__name__
        )
    state.notify({"type": "state", "status": "ended", "session_id": str(sid)})
