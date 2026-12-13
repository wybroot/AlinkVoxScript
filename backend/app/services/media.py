"""Local scratch only; durable media is registered via StorageService."""

import asyncio
import json
import math
import shutil
import tempfile
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from app.core.errors import AppError, ErrorCode


async def run_media(*args: str) -> bytes:
    process = await asyncio.create_subprocess_exec(
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, _ = await asyncio.wait_for(process.communicate(), timeout=3600)
    except BaseException:
        if process.returncode is None:
            process.kill()
            await process.wait()
        raise
    if process.returncode:
        raise AppError(ErrorCode.FILE_FORMAT_UNSUPPORTED, "无法解析音频流")
    return stdout


async def probe(path: Path, *, untrusted: bool = False) -> dict[str, Any]:
    async with asyncio.timeout(60 if untrusted else 3600):
        result: dict[str, Any] = json.loads(
            await run_media(
                "ffprobe",
                "-v",
                "error",
                *(
                    (
                        "-protocol_whitelist",
                        "file,pipe",
                        "-format_whitelist",
                        "mp3,wav,mov,aac,flac,ogg,matroska,avi",
                    )
                    if untrusted
                    else ()
                ),
                "-select_streams",
                "a:0",
                "-show_streams",
                "-show_format",
                "-of",
                "json",
                str(path),
            )
        )
    if not result.get("streams"):
        raise AppError(ErrorCode.FILE_FORMAT_UNSUPPORTED, "文件没有音频流")
    return result


async def validate_upload(path: Path, *, max_hours: float | None) -> None:
    try:
        metadata = await probe(path, untrusted=True)
    except TimeoutError:
        raise AppError(ErrorCode.FILE_FORMAT_UNSUPPORTED, "媒体探测超时") from None
    if max_hours is not None:
        try:
            duration = float(metadata["format"]["duration"])
            if not math.isfinite(duration) or duration < 0:
                raise ValueError
        except (KeyError, TypeError, ValueError):
            raise AppError(
                ErrorCode.FILE_FORMAT_UNSUPPORTED, "无法确定文件时长"
            ) from None
        if duration > max_hours * 3600:
            raise AppError(ErrorCode.FILE_TOO_LARGE, "文件超过时长上限")


async def playback(source: Path, destination: Path) -> int:
    await probe(source)
    await run_media(
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-y",
        "-i",
        str(source),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "aac",
        "-b:a",
        "48k",
        "-movflags",
        "+faststart",
        str(destination),
    )
    metadata = await probe(destination)
    return round(float(metadata["format"]["duration"]) * 1000)


@asynccontextmanager
async def normalized(source: Path, scratch: Path) -> AsyncIterator[Path]:
    await asyncio.to_thread(scratch.mkdir, parents=True, exist_ok=True)
    folder = Path(
        await asyncio.to_thread(tempfile.mkdtemp, prefix="normalized-", dir=scratch)
    )
    try:
        destination = folder / "normalized.wav"
        await run_media(
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-y",
            "-i",
            str(source),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            str(destination),
        )
        yield destination
    except BaseException:
        # A marker timestamps task failure rather than the start of a long job.
        await asyncio.to_thread((folder / ".failed").touch)
        raise
    else:
        await asyncio.to_thread(shutil.rmtree, folder)


async def cleanup_scratch(
    scratch: Path, *, now: float | None = None, dry_run: bool = False
) -> int:
    now = now if now is not None else time.time()
    removed = 0
    if not await asyncio.to_thread(scratch.exists):
        return removed
    for folder in await asyncio.to_thread(lambda: list(scratch.glob("normalized-*"))):
        marker = folder / ".failed"
        if (
            folder.is_dir()
            and not folder.is_symlink()
            and marker.is_file()
            and now - marker.stat().st_mtime >= 86400
        ):
            if not dry_run:
                await asyncio.to_thread(shutil.rmtree, folder)
            removed += 1
    return removed
