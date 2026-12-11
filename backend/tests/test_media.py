import os
import time
from pathlib import Path

import pytest

from app.core.errors import AppError, ErrorCode
from app.services.media import cleanup_scratch, normalized, playback, probe, run_media


async def test_playback_and_normalized_lifetimes(tmp_path: Path) -> None:
    """U-STOR-07/08: real ffmpeg, ffprobe and success/failure scratch cleanup."""
    source, output = tmp_path / "source.wav", tmp_path / "playback.m4a"
    await run_media(
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:duration=5",
        str(source),
    )
    duration = await playback(source, output)
    assert abs(duration - 5000) <= 100
    metadata = await probe(output)
    stream = metadata["streams"][0]
    assert stream["codec_name"] == "aac"
    assert stream["sample_rate"] == "16000" and stream["channels"] == 1
    # AAC bitrate is content-dependent; the command requests 48kbps, while
    # a deterministic sine often encodes below that target.
    assert 20000 < int(stream["bit_rate"]) < 55000
    assert output.read_bytes().find(b"moov") < output.read_bytes().find(b"mdat")
    scratch = tmp_path / "tmp"
    async with normalized(source, scratch) as wav:
        assert wav.exists()
        assert (await probe(wav))["streams"][0]["codec_name"] == "pcm_s16le"
    assert not wav.exists()
    with pytest.raises(RuntimeError):
        async with normalized(source, scratch) as failed:
            raise RuntimeError("mock ASR failed")
    assert failed.exists()
    assert await cleanup_scratch(scratch) == 0
    marker = failed.parent / ".failed"
    os.utime(marker, (time.time() - 86401, time.time() - 86401))
    assert await cleanup_scratch(scratch) == 1
    assert not failed.exists()
    assert await cleanup_scratch(tmp_path / "missing") == 0


async def test_corrupt_media_rejected(tmp_path: Path) -> None:
    source = tmp_path / "fake.mp3"
    source.write_text("not audio")
    with pytest.raises(AppError) as error:
        await playback(source, tmp_path / "bad.m4a")
    assert error.value.code == ErrorCode.FILE_FORMAT_UNSUPPORTED
