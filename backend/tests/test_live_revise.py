from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.models import Segment
from app.services.asr.base import ASRSegment, TranscriptResult
from app.services.live.revise import revise
from app.services.live.vad import SpeechCut
from tests.test_jobs import jobs_env as jobs_env  # noqa: F401
from tests.test_live_pipeline import decoder as decoder  # noqa: F401
from tests.test_live_sessions import live_env as live_env  # noqa: F401
from tests.test_transcription_pipeline import pipeline as pipeline  # noqa: F401

pytestmark = pytest.mark.integration


def result(*parts):
    return TranscriptResult(
        language="zh",
        duration_ms=2000,
        segments=tuple(
            ASRSegment(start_ms=start, end_ms=end, text=text)
            for start, end, text in parts
        ),
    )


async def test_joint_context_corrects_previous_once_without_joining_text(
    decoder, live_env
):
    pipe, events = decoder
    pcm = b"\1\0" * 16000 + b"\2\0" * 16000
    pipe.ring.append(pcm)
    pipe.recognize = AsyncMock(
        side_effect=[
            result((0, 1000, "今天谈产品")),
            result((0, 1000, "今天谈产品")),
            result((0, 1000, "的转写架构")),
            result((0, 1000, "今天谈声笺"), (1000, 2000, "的转写架构")),
            result((0, 1000, "再次修改"), (1000, 2000, "的转写架构")),
        ]
    )
    for i in (0, 1):
        await pipe.final(
            SpeechCut(
                16000 * i,
                16000 * (i + 1),
                pcm[32000 * i : 32000 * (i + 1)],
                16000,
                False,
            )
        )
    assert pipe.recognize.await_args.args == (pcm, None)
    assert events[-1] == {
        "type": "seg_revise",
        "seq": 1,
        "seg_id": "f-1",
        "text": "今天谈声笺",
        "revised": True,
    }
    await revise(pipe, 2)
    assert len(events) == 3
    async with live_env["factory"]() as db:
        rows = (await db.scalars(select(Segment).order_by(Segment.seq))).all()
        assert [(r.text, r.revised) for r in rows] == [
            ("今天谈声笺", True),
            ("的转写架构", False),
        ]


async def test_threshold_exact_and_duplicate_updates(decoder):
    pipe, events = decoder
    pcm = b"\1\0" * 16000
    pipe.ring.append(pcm)
    before = "a" * 20
    pipe.recognize = AsyncMock(
        side_effect=[
            result((0, 1000, t))
            for t in (before, before, "a" * 19 + "b", "a" * 18 + "bb")
        ]
    )
    await pipe.final(SpeechCut(0, 16000, pcm, 16000, False))
    await revise(pipe, 1)
    assert len(events) == 1
    await revise(pipe, 1)
    await revise(pipe, 1)
    assert len(events) == 2 and events[1]["text"] == "a" * 18 + "bb"
    assert pipe.recognize.await_count == 4


async def test_ambiguous_merged_hypothesis_and_eviction_keep_original(decoder):
    pipe, events = decoder
    pcm = b"\1\0" * 16000
    for i in range(2):
        pipe.ring.append(pcm)
        await pipe.final(SpeechCut(i * 16000, (i + 1) * 16000, pcm, 16000, True))
    pipe.recognize = AsyncMock(return_value=result((0, 2000, "两句合并不能可靠拆分")))
    await revise(pipe, 2)
    await revise(pipe, 3)
    for _ in range(32):
        pipe.ring.append(pcm)
    await revise(pipe, 2)
    assert pipe.recognize.await_count == 1 and len(events) == 2
    await pipe.final(SpeechCut(34 * 16000, 35 * 16000, pcm, 16000, False))
    assert pipe.recognize.await_count == 2 and len(events) == 3
