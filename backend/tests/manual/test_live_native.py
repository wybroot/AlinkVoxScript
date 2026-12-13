"""Opt-in offline WebSocket + Silero + native ASR acceptance."""

import asyncio
import os
import subprocess
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import select

from app.models import EngineConfig, Segment
from app.services.engines import encrypt
from app.services.live.capture import CaptureTimings
from tests.test_jobs import jobs_env as jobs_env  # noqa: F401
from tests.test_live_capture import begin, capture, eventually
from tests.test_live_capture import capture_env as capture_env  # noqa: F401
from tests.test_live_sessions import create, start
from tests.test_live_sessions import live_env as live_env  # noqa: F401
from tests.test_transcription_pipeline import pipeline as pipeline  # noqa: F401


@pytest.mark.slow
@pytest.mark.skipif(
    not os.getenv("LIVE_TEST_AUDIO"), reason="Explicit offline speech input only"
)
async def test_live_native(capture_env):
    env = capture_env
    settings = env["settings"].model_copy(
        update={
            "whisper_model_dir": Path(os.environ["LIVE_MODEL_DIR"]),
            "asr_device": "cpu",
        }
    )
    env["manager"].settings = env["app"].state.settings = settings
    env["manager"].timings = CaptureTimings(ping=60, poll=0.02)
    async with env["factory"].begin() as db:
        config = await db.get(EngineConfig, env["engine_id"])
        config.provider = "faster_whisper"
        config.config_encrypted = encrypt(settings, {"model": "tiny"})
    sid = (await create(env, language="en", save_audio=False))["id"]
    token = (await start(env, sid))["capture_token"]
    pcm = (
        await asyncio.to_thread(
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
    ).stdout
    async with capture(env, sid, token) as ws:
        await begin(ws)
        state = env["manager"].states[UUID(sid)]
        for offset in range(0, len(pcm), 6400):
            await ws.send(pcm[offset : offset + 6400])
            await asyncio.sleep(0.2)
        await eventually(lambda: state.pcm.received_bytes == len(pcm))
        await eventually(lambda: state.pipeline.worker.done(), seconds=30)
        async with env["factory"]() as db:
            rows = (await db.scalars(select(Segment).order_by(Segment.seq))).all()
            assert rows and [r.seq for r in rows] == list(range(1, len(rows) + 1))
            assert all(r.text.strip() and r.end_ms <= len(pcm) // 32 for r in rows)
            print(
                "native final rows",
                len(rows),
                "characters",
                sum(len(r.text) for r in rows),
            )
