from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from sqlalchemy import select

from app.models import Segment, SystemSetting
from app.services.live.agreement import Agreement
from app.services.live.latency import LiveLatency, percentiles
from app.services.live.vad import StreamingSegmenter
from tests.eval.wer import score
from tests.test_jobs import jobs_env as jobs_env  # noqa: F401
from tests.test_live_capture import begin, capture, live
from tests.test_live_capture import capture_env as capture_env  # noqa: F401
from tests.test_live_pipeline import message
from tests.test_live_sessions import live_env as live_env  # noqa: F401
from tests.test_live_vad import LabelDetector, feed
from tests.test_live_viewer import join, viewer
from tests.test_transcription_pipeline import pipeline as pipeline  # noqa: F401


def test_wer_counts_insertions_deletions_substitutions():
    assert score("声笺, Hello!", "声笺 hello")["wer"] == 0
    assert score("a b c d e", "z a b x d")["wer"] == 0.6
    with pytest.raises(ValueError):
        score("", "text")


def test_common_prefix_trim_and_force_remaining():
    state = Agreement()
    assert state.update("开个会", 16000) == ("开个会", False)
    assert state.update("开场讨论", 32000) == ("开场讨论", False)
    assert state.trimmed == 0
    assert state.update("开场介绍", 48000) == ("开场", True)
    assert state.trimmed == 24000
    assert state.update("介绍系统", 32000) == ("开场介绍", True)
    assert state.trimmed == 40000
    assert state.finish("") == "开场介绍系统"
    english = Agreement()
    assert english.update("Here we go", 16000) == ("Here we go", False)
    assert english.update("Here we are", 32000) == ("Here we", True)
    assert english.finish("are now") == "Here we are now"


def test_maximum_is_exact_not_rounded_to_silero_blocks():
    vad = StreamingSegmenter(LabelDetector())
    vad.max_samples = 240000
    pcm = b"\1\0" * 240320
    cuts, _, _ = feed(pcm, segmenter=vad)
    assert cuts[0].forced and cuts[0].end_ms == 15000
    assert b"".join(c.pcm for c in cuts + vad.flush()) == pcm


def test_session_percentiles_and_frame_expiry():
    metrics = LiveLatency()
    metrics.received(0, 1)
    metrics.received(160, 1.1)
    metrics.received(960, 1.2)
    metrics.broadcast("seg_final", 0, 60, 1.5)
    metrics.received(1280, 1.6)
    metrics.broadcast("seg_partial", 0, 80, 1.7)
    report = metrics.summary()
    assert report["seg_final_first"] == {"count": 1, "p50_ms": 300, "p95_ms": 300}
    assert report["seg_partial_last"]["p95_ms"] == 100
    assert report["seg_partial_first"]["p95_ms"] == 500
    assert percentiles(list(range(1, 101))) == {
        "count": 100,
        "p50_ms": 50,
        "p95_ms": 95,
    }
    assert percentiles([]) == {"count": 0}
    metrics.received(320 * 7600, 2.0)
    metrics.broadcast("seg_final", 0, 60, 3)
    assert metrics.missed == 2


@pytest.mark.integration
@pytest.mark.parametrize("strategy", ["fixed_window", "local_agreement"])
async def test_cumulative_delivery_and_storage(capture_env, strategy, monkeypatch):
    env = capture_env
    async with env["factory"].begin() as db:
        await db.merge(SystemSetting(key="streaming_strategy", value=strategy))
    sid, token = await live(env)
    agreement = strategy == "local_agreement"
    async with capture(env, sid, token) as host, viewer(env, sid) as audience:
        await begin(host)
        await join(audience)
        state = env["manager"].states[UUID(sid)]
        state.segmenter.detector = LabelDetector()
        pipe = state.pipeline
        assert bool(pipe.agreement) == agreement
        texts = (
            ["start the meeting", "start the session", "session now"]
            if agreement
            else ["start the", "start the session now"]
        )
        pipe.recognize = AsyncMock(side_effect=[SimpleNamespace(text=t) for t in texts])
        monkeypatch.setattr("app.services.live.pipeline.revise", AsyncMock())

        async def send(data):
            await host.send(data)
            event = await message(audience)
            assert event == await message(host)
            return event

        first = await send(b"\1\0" * 32640)
        assert first["type"] == "seg_partial"
        if agreement:
            pipe.last_preview = -10
            prefix = await send(b"\1\0" * 16640)
            assert prefix["seq"] == 1 and prefix["text"] == "start the"
            assert prefix["type"] == "seg_final"
            assert first["seg_id"] == prefix["seg_id"]
        final = await send(bytes(19200))
        assert final["seq"] == 1 and final["type"] == "seg_final"
        assert final["text"] == "start the session now"
        async with env["factory"]() as db:
            row = (await db.scalars(select(Segment))).one()
            assert (row.text, row.end_ms) == (final["text"], final["end_ms"])
        async with viewer(env, sid) as again:
            backlog = await join(again)
            assert [s["text"] for s in backlog["segments"]] == [final["text"]]
