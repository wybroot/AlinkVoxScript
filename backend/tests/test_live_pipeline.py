import asyncio
import json
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from sqlalchemy import select

from app.models import LiveSession, Segment
from app.services.asr.base import TranscriptResult
from app.services.live.buffer import PCMBuffer
from app.services.live.pipeline import LivePipeline
from app.services.live.vad import SpeechCut, StreamingSegmenter
from tests.test_jobs import jobs_env as jobs_env  # noqa: F401
from tests.test_live_capture import begin, capture, eventually, live
from tests.test_live_capture import capture_env as capture_env  # noqa: F401
from tests.test_live_sessions import live_env as live_env  # noqa: F401
from tests.test_live_vad import LabelDetector
from tests.test_transcription_pipeline import pipeline as pipeline  # noqa: F401

pytestmark = pytest.mark.integration


@pytest.fixture
async def decoder(live_env):
    env = live_env
    sid, _ = await live(env)
    async with env["factory"]() as db:
        item = await db.get(LiveSession, UUID(sid))
    events = []
    decoder = LivePipeline(
        env["manager"].engine,
        env["redis"],
        env["settings"],
        item,
        PCMBuffer(),
        events.append,
        AsyncMock(),
    )
    try:
        yield decoder, events
    finally:
        await decoder.close()


async def message(ws):
    async with asyncio.timeout(6):
        while True:
            event = json.loads(await ws.recv())
            if event["type"] != "ping":
                return event
            await ws.send('{"type":"pong"}')


async def test_capture_preview_cache_and_durable_final(capture_env):
    env = capture_env
    sid, token = await live(env)
    async with capture(env, sid, token) as ws:
        await begin(ws)
        state = env["manager"].states[UUID(sid)]
        state.segmenter.detector = LabelDetector()
        await ws.send(b"\1\0" * 32640)
        preview = await message(ws)
        assert preview["type"] == "seg_partial" and preview["seg_id"] == "u-1"
        key = f"live:partial:{sid}"
        assert json.loads(await env["redis"].get(key)) == preview
        assert 590 <= await env["redis"].ttl(key) <= 600
        async with env["factory"]() as db:
            assert await db.scalar(select(Segment)) is None
        await ws.send(bytes(20000))
        final = await message(ws)
        assert final["type"] == "seg_final" and final["seq"] == 1
        assert final["seg_id"] == "f-1" and final["speaker"] is None
        assert final["start_ms"] == 0 and final["end_ms"] == 2560
        assert not await env["redis"].exists(key)
        result = await env["client"].get(
            f"/api/live-sessions/{sid}/segments", headers=env["headers"]
        )
        assert result.json()["segments"][0]["text"] == final["text"]


async def test_partial_throttle_and_replacement(decoder, monkeypatch):
    pipe, events = decoder
    vad = StreamingSegmenter(LabelDetector())
    now = 1.0
    monkeypatch.setattr("app.services.live.pipeline.monotonic", lambda: now)

    async def push(n):
        await pipe.submit(vad.feed(pipe.ring.append(b"\1\0" * n)), vad)
        if pipe.worker:
            await pipe.worker

    await push(31040)
    assert not events
    await push(1600)
    now += 1.99
    await push(16000)
    assert len(events) == 1
    now += 0.02
    await push(16000)
    assert [e["seg_id"] for e in events] == ["u-1", "u-1"]
    assert events[-1]["end_ms"] > events[0]["end_ms"]
    pipe.stopping = True
    now += 3
    await push(320)
    assert len(events) == 2


async def test_inflight_preview_cannot_overtake_final(decoder):
    pipe, events = decoder
    vad = StreamingSegmenter(LabelDetector())
    original = pipe.recognize
    release = asyncio.Event()
    started = asyncio.Event()
    calls = []

    async def delayed(pcm, prompt=None):
        calls.append(prompt)
        started.set()
        await release.wait()
        return await original(pcm, prompt)

    pipe.recognize = delayed
    await pipe.submit(vad.feed(pipe.ring.append(b"\1\0" * 32640)), vad)
    await asyncio.wait_for(started.wait(), 2)
    await pipe.submit(vad.feed(pipe.ring.append(b"\1\0" * 3200)), vad)
    await pipe.submit(vad.feed(pipe.ring.append(bytes(20480))), vad)
    assert len(calls) == 1 and not events
    release.set()
    await pipe.worker
    assert [e["type"] for e in events] == ["seg_final"]


async def test_context_and_seq_use_last_two_committed_finals(decoder):
    pipe, events = decoder
    original = pipe.recognize
    pipe.recognize = AsyncMock(wraps=original)
    for i in range(4):
        await pipe.final(
            SpeechCut(
                i * 16000,
                (i + 1) * 16000,
                (2000 if i % 2 else 1).to_bytes(2, "little") * 16000,
                16000,
                True,
            )
        )
    assert [e["seq"] for e in events] == [1, 2, 3, 4]
    prompts = [c.args[1] for c in pipe.recognize.await_args_list]
    assert prompts == [
        None,
        events[0]["text"],
        "。".join(e["text"] for e in events[:2]),
        "。".join(e["text"] for e in events[1:3]),
    ]


async def test_empty_result_and_decode_failure_and_backpressure(decoder):
    pipe, events = decoder
    vad = StreamingSegmenter(LabelDetector())
    cut = SpeechCut(0, 16000, bytes(32000), 16000, True)
    pipe.recognize = AsyncMock(
        return_value=TranscriptResult(language="zh", duration_ms=1000)
    )
    await pipe.final(cut)
    assert not events
    pipe.recognize.side_effect = RuntimeError("private-engine-detail")
    await pipe.submit([cut], vad)
    await eventually(lambda: pipe.worker.done())
    pipe.abort.assert_awaited_once_with(pipe.sid, "LIVE_RECOGNITION_FAILED")
    await pipe.submit([cut] * 9, vad)
    pipe.abort.assert_awaited_with(pipe.sid, "LIVE_ASR_OVERLOADED")
    await pipe.close()
    await pipe.submit([cut], vad)
    assert not pipe.finals
