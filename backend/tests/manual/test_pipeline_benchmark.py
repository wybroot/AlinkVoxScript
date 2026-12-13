"""Opt-in genuine 600-second CPU file pipeline; no model/network downloads."""

import asyncio
import json
import os
import time
from pathlib import Path

import pytest
from sqlalchemy import select

from app.models import EngineConfig, Job, Segment, Transcript, UsageRecord
from app.services.engines import encrypt
from app.services.media import run_media
from tests.test_jobs import jobs_env as jobs_env  # noqa: F401
from tests.test_transcription_pipeline import original, run  # noqa: F401
from tests.test_transcription_pipeline import pipeline as pipeline

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("REAL_PIPELINE_BENCHMARK") != "1",
        reason="Explicit offline model benchmark only",
    ),
]


async def test_ten_minute_real_pipeline(pipeline, tmp_path):
    env = pipeline
    env["settings"] = env["settings"].model_copy(
        update={"whisper_model_dir": Path("/tmp/m1-6-models")}
    )
    env["app"].state.settings = env["settings"]
    source = tmp_path / "ten-minutes.wav"
    await run_media(
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-stream_loop",
        "-1",
        "-i",
        "/tmp/m1-6-jfk.flac",
        "-t",
        "600",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "pcm_s16le",
        "-y",
        str(source),
    )
    async with env["factory"].begin() as db:
        config = await db.get(EngineConfig, env["engine_id"])
        config.provider = "faster_whisper"
        config.config_encrypted = encrypt(
            env["settings"], {"model": "tiny", "compute_type": "int8", "cpu_threads": 4}
        )
    fid = await original(env, source.read_bytes())
    start = time.monotonic()
    response = await env["client"].post(
        "/api/transcripts",
        headers=env["headers"],
        json={
            "file_id": str(fid),
            "language": "en",
            "title": "600 second genuine CPU benchmark",
        },
    )
    assert response.status_code == 202, response.text
    from uuid import UUID

    await run(env, UUID(response.json()["job_id"]))
    elapsed = time.monotonic() - start
    async with env["factory"]() as db:
        job = await db.get(Job, UUID(response.json()["job_id"]))
        transcript = await db.get(Transcript, UUID(response.json()["transcript_id"]))
        segments = (await db.scalars(select(Segment).order_by(Segment.seq))).all()
        usage = (await db.scalars(select(UsageRecord))).one()
        report = {
            "duration_ms": transcript.duration_ms,
            "elapsed_seconds": elapsed,
            "provider": "faster_whisper",
            "model": "tiny",
            "device": "cpu",
            "compute_type": "int8",
            "language": "en",
            "fixture": "JFK public speech repeated to 600 seconds",
            "status": job.status,
            "progress": job.progress,
            "segments": len(segments),
            "usage_audio_ms": usage.audio_ms,
            "text_prefix": segments[0].text if segments else None,
        }
        await asyncio.to_thread(
            Path("/tmp/m1-7-benchmark.json").write_text,
            json.dumps(report, ensure_ascii=False, indent=2),
        )
        assert job.status == "done" and job.progress == 100
        assert transcript.duration_ms == 600000 and usage.audio_ms == 600000
        assert segments and elapsed < 1800
