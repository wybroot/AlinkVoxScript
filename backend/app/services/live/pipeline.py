"""One serial decoder per live session, independent of the capture connection."""

import asyncio
import wave
from collections import deque
from collections.abc import Awaitable, Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import UUID

import structlog
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.config import Settings
from app.models import LiveSession, Segment
from app.services.asr.base import AudioRef, TranscriptResult, run_blocking
from app.services.asr.registry import build_engine
from app.services.engines import snapshot
from app.services.live.agreement import Agreement
from app.services.live.buffer import SAMPLE_RATE, PCMBuffer
from app.services.live.events import Event, publish
from app.services.live.latency import LiveLatency
from app.services.live.revise import revise
from app.services.live.sessions import ACTIVE, get_session
from app.services.live.vad import SpeechCut, StreamingSegmenter


def write_wav(path: Path, pcm: bytes) -> None:
    with wave.open(str(path), "wb") as output:
        output.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "NONE"))
        output.writeframes(pcm)


class LivePipeline:
    def __init__(
        self,
        engine: AsyncEngine,
        redis: Redis,
        settings: Settings,
        item: LiveSession,
        ring: PCMBuffer,
        notify: Callable[[Event], None],
        abort: Callable[[UUID, str], Awaitable[None]],
        *,
        agreement: bool = False,
    ) -> None:
        config = snapshot(settings, item.engine_snapshot_encrypted)
        self.adapter = build_engine(config.provider, config.config, settings)
        self.hotwords = " ".join(config.hotwords) or None
        self.engine, self.redis, self.sid = engine, redis, item.id
        self.language, self.ring = item.language, ring
        self.notify, self.abort = notify, abort
        self.finals: deque[SpeechCut] = deque()
        self.worker: asyncio.Task[None] | None = None
        self.generation = 1
        self.last_preview = -float("inf")
        self.stopping = False
        self.closed = False
        self.latency = LiveLatency()
        self.agreement = Agreement() if agreement else None
        self.interval = 1 if agreement else 2

    async def recognize(
        self, pcm: bytes, prompt: str | None = None
    ) -> TranscriptResult:
        # Recognition scratch only. Never retain audio from a no-recording session.
        with TemporaryDirectory(prefix="live-asr-") as directory:
            path = Path(directory) / "input.wav"
            await run_blocking(lambda _: write_wav(path, pcm))
            return await self.adapter.transcribe(
                AudioRef(path, live=True, hotwords=self.hotwords),
                language=self.language,
                context_prompt=prompt,
            )

    async def emit(self, event: Event) -> None:
        await publish(self.redis, self.sid, event)
        if event["type"] in ("seg_partial", "seg_final"):
            self.latency.broadcast(
                event["type"], event["start_ms"], event["end_ms"], monotonic()
            )
        self.notify(event)

    async def submit(self, cuts: list[SpeechCut], vad: StreamingSegmenter) -> None:
        if self.closed:
            return
        if len(self.finals) + len(cuts) > 8:
            await self.abort(self.sid, "LIVE_ASR_OVERLOADED")
            return
        self.generation += len(cuts)
        self.finals.extend(cuts)
        if self.worker is not None and not self.worker.done():
            return
        preview = None
        if not self.finals:
            now = monotonic()
            if (
                self.stopping
                or vad.buffered_samples < self.interval * SAMPLE_RATE
                or now - self.last_preview < self.interval
            ):
                return
            end = vad.processed_samples
            start = end - vad.buffered_samples
            preview = SpeechCut(
                start, end, self.ring.audio_between(start, end), 0, False
            )
            self.last_preview = now
        self.worker = asyncio.create_task(self._run(preview, self.generation))

    async def _run(self, preview: SpeechCut | None, generation: int) -> None:
        try:
            if preview is not None and self.agreement:
                await self._agree(preview, self.agreement, generation)
            elif preview is not None:
                result = await self.recognize(preview.pcm)
                if (
                    generation == self.generation
                    and not self.stopping
                    and result.text.strip()
                ):
                    await self.emit(
                        {
                            "type": "seg_partial",
                            "seg_id": f"u-{generation}",
                            "text": result.text,
                            "start_ms": preview.start_ms,
                            "end_ms": preview.end_ms,
                        }
                    )
            while self.finals and not self.closed:
                await self.final(self.finals.popleft())
        except Exception as exc:
            structlog.get_logger().error(
                "live_decode_failed", error_type=type(exc).__name__
            )
            await self.abort(self.sid, "LIVE_RECOGNITION_FAILED")

    async def final(self, cut: SpeechCut) -> None:
        if self.agreement:
            await self._agree(cut, self.agreement, None)
            return
        async with AsyncSession(self.engine) as db:
            item = await get_session(db, self.sid)
            if item.status not in ACTIVE:
                return
            rows = (
                await db.scalars(
                    select(Segment)
                    .where(Segment.transcript_id == item.transcript_id)
                    .order_by(Segment.seq.desc())
                    .limit(2)
                )
            ).all()
        prompt = "。".join(row.text for row in reversed(rows)) or None
        result = await self.recognize(cut.pcm, prompt)
        if not result.text.strip():
            await self.redis.delete(f"live:partial:{self.sid}")
            return
        seq = rows[0].seq + 1 if rows else 1
        await self._confirm(cut, seq, result.text)
        if not cut.forced:
            await revise(self, seq)

    async def _agree(
        self, cut: SpeechCut, state: Agreement, generation: int | None
    ) -> None:
        remaining = cut.pcm[state.trimmed * 2 :]
        hypothesis = ""
        if remaining:
            result = await self.recognize(remaining, state.prompt or None)
            hypothesis = result.text.strip()
        extending = bool(state.committed)
        if generation is not None:
            if not hypothesis or generation != self.generation or self.stopping:
                return
            text, stable = state.update(hypothesis, len(remaining) // 2)
            if not stable:
                await self.emit(
                    {
                        "type": "seg_partial",
                        "seq": state.seq,
                        "seg_id": f"f-{state.seq}",
                        "text": text,
                        "start_ms": cut.start_ms,
                        "end_ms": cut.end_ms,
                    }
                )
                return
            await self._confirm(
                cut,
                state.seq,
                text,
                extending,
                end=(cut.start_sample + state.trimmed) // 16,
            )
            return

        text = state.finish(hypothesis)
        if text:
            await self._confirm(cut, state.seq, text, extending)
            if not cut.forced:
                await revise(self, state.seq)
        else:
            await self.redis.delete(f"live:partial:{self.sid}")
        self.agreement = Agreement(
            seq=state.seq + int(bool(text)), prompt=text or state.prompt
        )

    async def _confirm(
        self,
        cut: SpeechCut,
        seq: int,
        text: str,
        extending: bool = False,
        *,
        end: int | None = None,
    ) -> None:
        end_ms = end if end is not None else cut.end_ms
        async with AsyncSession(self.engine) as db, db.begin():
            item = await get_session(db, self.sid, lock=True)
            if item.status not in ACTIVE or self.closed:
                return
            if extending:
                row = (
                    await db.scalars(
                        select(Segment)
                        .where(
                            Segment.transcript_id == item.transcript_id,
                            Segment.seq == seq,
                        )
                        .with_for_update()
                    )
                ).one()
                if row.end_ms == end_ms and row.text == text:
                    return
                row.text, row.end_ms = text, end_ms
            else:
                db.add(
                    Segment(
                        transcript_id=item.transcript_id,
                        seq=seq,
                        start_ms=cut.start_ms,
                        end_ms=end_ms,
                        text=text,
                    )
                )
        await self.emit(
            {
                "type": "seg_final",
                "seq": seq,
                "seg_id": f"f-{seq}",
                "text": text,
                "start_ms": cut.start_ms,
                "end_ms": end_ms,
                "speaker": None,
            }
        )

    async def close(self) -> None:
        if not self.closed:
            structlog.get_logger().info(
                "live_latency", session_id=str(self.sid), **self.latency.summary()
            )
        self.closed = True
        self.finals.clear()
        if self.worker and self.worker is not asyncio.current_task():
            self.worker.cancel()
            await asyncio.gather(self.worker, return_exceptions=True)
