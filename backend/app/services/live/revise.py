"""Re-decode adjacent utterances, preserving each confirmed segment's identity."""

from datetime import UTC, datetime
from difflib import SequenceMatcher
from typing import TYPE_CHECKING

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Segment
from app.services.asr.base import TranscriptResult
from app.services.live.sessions import ACTIVE, get_session

if TYPE_CHECKING:
    from app.services.live.pipeline import LivePipeline


def align(rows: list[Segment], result: TranscriptResult) -> list[str]:
    # Word timestamps aren't available. A span covering two utterances is
    # ambiguous; never put the entire joint hypothesis into either row.
    origin = rows[0].start_ms
    texts = [""] * len(rows)
    for part in result.segments:
        overlaps = [
            i
            for i, row in enumerate(rows)
            if part.start_ms + origin < row.end_ms
            and part.end_ms + origin > row.start_ms
        ]
        if len(overlaps) > 1:
            return []
        if overlaps:
            texts[overlaps[0]] += part.text
    return texts


async def revise(pipe: "LivePipeline", seq: int) -> None:
    async with AsyncSession(pipe.engine) as db:
        item = await get_session(db, pipe.sid)
        if item.status not in ACTIVE:
            return
        recent = (
            await db.scalars(
                select(Segment)
                .where(Segment.transcript_id == item.transcript_id, Segment.seq <= seq)
                .order_by(Segment.seq.desc())
                .limit(4)
            )
        ).all()
    if not recent or recent[0].seq != seq or recent[0].revised:
        return
    rows = list(reversed(recent[:2]))
    if rows[-1].end_ms - rows[0].start_ms > 25000:
        return
    try:
        pcm = pipe.ring.audio_between(rows[0].start_ms * 16, rows[-1].end_ms * 16)
    except ValueError:
        return  # Already evicted while ASR was busy.
    prompt = "。".join(row.text for row in reversed(recent[2:])) or None
    result = await pipe.recognize(pcm, prompt)
    candidates = align(rows, result)
    for row, text in zip(rows, candidates, strict=False):
        if (
            row.revised
            or not text.strip()
            or SequenceMatcher(None, row.text, text).ratio() >= 0.95
        ):
            continue
        async with AsyncSession(pipe.engine) as db, db.begin():
            item = await get_session(db, pipe.sid, lock=True)
            if pipe.closed or item.status not in ACTIVE:
                return
            changed = await db.scalar(
                update(Segment)
                .where(
                    Segment.id == row.id,
                    Segment.revised.is_(False),
                    Segment.text == row.text,
                )
                .values(text=text, revised=True, updated_at=datetime.now(UTC))
                .returning(Segment.id)
            )
        if changed:
            await pipe.emit(
                {
                    "type": "seg_revise",
                    "seq": row.seq,
                    "seg_id": f"f-{row.seq}",
                    "text": text,
                    "revised": True,
                }
            )
