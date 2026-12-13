"""Opt-in single-viewer realtime replay, run with pytest -s tests/perf/latency.py."""

import asyncio
import json
import os
import subprocess
from pathlib import Path
from time import monotonic
from uuid import UUID

import pytest
from sqlalchemy import select

from app.models import EngineConfig, Segment, SystemSetting
from app.services.engines import encrypt
from app.services.live.capture import CaptureTimings
from app.services.live.latency import percentiles
from tests.test_jobs import jobs_env as jobs_env  # noqa: F401
from tests.test_live_capture import begin, capture
from tests.test_live_capture import capture_env as capture_env  # noqa: F401
from tests.test_live_sessions import create, start
from tests.test_live_sessions import live_env as live_env  # noqa: F401
from tests.test_live_viewer import join, viewer
from tests.test_transcription_pipeline import pipeline as pipeline  # noqa: F401


async def listen(ws, events=None):
    async for data in ws:
        event = json.loads(data)
        if event["type"] == "ping":
            await ws.send('{"type":"pong"}')
        elif event["type"] == "session_ended":
            assert not event.get("failed")
            return
        elif events is not None and event["type"].startswith("seg_"):
            events.append((monotonic(), event))
    if events is not None:
        raise AssertionError("Missing terminal event")


@pytest.mark.slow
@pytest.mark.skipif(
    not os.getenv("LIVE_TEST_AUDIO"), reason="provide local speech audio"
)
async def test_latency(capture_env):
    env = capture_env
    strategy = os.getenv("LIVE_STRATEGY", "fixed_window")
    settings = env["settings"].model_copy(
        update={
            "whisper_model_dir": Path(os.environ["LIVE_MODEL_DIR"]),
            "asr_device": os.getenv("LIVE_DEVICE", "cpu"),
        }
    )
    env["manager"].settings = env["app"].state.settings = settings
    env["manager"].timings = CaptureTimings(poll=0.02)
    async with env["factory"].begin() as db:
        config = await db.get(EngineConfig, env["engine_id"])
        config.provider = "faster_whisper"
        config.config_encrypted = encrypt(
            settings, {"model": os.getenv("LIVE_MODEL", "tiny")}
        )
        await db.merge(SystemSetting(key="streaming_strategy", value=strategy))
    conversion = await asyncio.to_thread(
        subprocess.run,
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-i",
            os.environ["LIVE_TEST_AUDIO"],
            "-ar",
            "16000",
            "-ac",
            "1",
            "-f",
            "s16le",
            "pipe:1",
        ],
        check=True,
        capture_output=True,
    )
    pcm = conversion.stdout
    repeats = int(os.getenv("LIVE_REPEAT", "1"))
    pcm = pcm * repeats + bytes(32000 * int(os.getenv("LIVE_PAD", "0")))
    assert pcm
    sid = (
        await create(env, language=os.getenv("LIVE_LANGUAGE", "en"), save_audio=False)
    )["id"]
    token = (await start(env, sid))["capture_token"]
    events = []
    sent = []
    async with capture(env, sid, token) as host, viewer(env, sid) as audience:
        await begin(host)
        await join(audience)
        state = env["manager"].states[UUID(sid)]
        async with asyncio.TaskGroup() as group:
            host_reader = group.create_task(listen(host))
            audience_reader = group.create_task(listen(audience, events))
            before = monotonic()
            for pos in range(0, len(pcm), 640):
                await asyncio.sleep(max(0, before + pos / 32000 - monotonic()))
                sent.append(monotonic())
                await host.send(pcm[pos : pos + 640])
            host_reader.cancel()
            await host.send('{"type":"stop"}')
            await asyncio.wait_for(audience_reader, 60)
    assert state.pcm.received_bytes == len(pcm)
    async with env["factory"]() as db:
        rows = (await db.scalars(select(Segment).order_by(Segment.seq))).all()
    summary = state.pipeline.latency.summary()
    assert not summary["missed"] and rows
    finals = {}
    for _, e in events:
        if e["type"] == "seg_final":
            assert e["seq"] in (len(finals), len(finals) + 1)
            finals[e["seq"]] = e["text"]
        elif e["type"] == "seg_revise":
            assert e["seq"] in finals
            finals[e["seq"]] = e["text"]
    assert finals == {r.seq: r.text for r in rows}
    for kind in ("seg_partial", "seg_final"):
        subset = [(t, e) for t, e in events if e["type"] == kind]
        summary[kind + "_viewer"] = percentiles(
            [(t - sent[max(0, (e["end_ms"] - 1) // 20)]) * 1000 for t, e in subset]
        )
    summary.update(
        strategy=strategy,
        seconds=len(pcm) / 32000,
        segments=len(rows),
        revisions=sum(e["type"] == "seg_revise" for _, e in events),
        overwrites=sum(e["type"] == "seg_final" for _, e in events) - len(rows),
    )
    output = Path(os.environ["LIVE_REPORT_DIR"])
    if strategy not in ("fixed_window", "local_agreement"):
        raise ValueError("Unknown strategy")
    await asyncio.to_thread(output.mkdir, parents=True, exist_ok=True)
    await asyncio.to_thread(
        (output / (strategy + ".txt")).write_text,
        "\n".join(r.text for r in rows),
        encoding="utf8",
    )
    await asyncio.to_thread(
        (output / (strategy + ".json")).write_text,
        json.dumps(summary, indent=2),
        encoding="utf8",
    )
    print(json.dumps(summary))
