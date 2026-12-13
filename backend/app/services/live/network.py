"""Pull a configured network microphone through the live capture pipeline."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import aclosing
from time import monotonic
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import LiveSession, User
from app.services.live.capture import CaptureManager, CaptureState

SETTING = "network_audio_source"
RETRY_SECONDS = 5
StreamIssue = Literal["timeout", "unavailable", "no_audio", "disconnected"]


def issue(error: OSError | StopAsyncIteration, received: bool) -> StreamIssue:
    if isinstance(error, TimeoutError):
        return "timeout"
    if isinstance(error, OSError):
        return "unavailable"
    return "disconnected" if received else "no_audio"


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(min_length=1, max_length=2048, repr=False)
    channel: int | None = Field(default=None, strict=True, ge=1, le=8)

    @field_validator("url")
    @classmethod
    def check_url(cls, value: str) -> str:
        if any(ord(c) <= 32 for c in value) or "\\" in value:
            raise ValueError("流地址无效")
        parsed = urlsplit(value)
        if (
            parsed.scheme not in {"rtsp", "srt"}
            or not parsed.hostname
            or parsed.fragment
        ):
            raise ValueError("需要 RTSP 或 SRT 输入地址")
        if parsed.port == 0 or (parsed.scheme == "srt" and not parsed.port):
            raise ValueError("端口无效")
        return value


async def frames(source: Source) -> AsyncGenerator[bytes, None]:
    rtsp = urlsplit(source.url).scheme == "rtsp"
    args = ["-rtsp_transport", "tcp"] if rtsp else []
    if source.channel:
        channel = ["-af", f"pan=mono|c0=c{source.channel - 1}"]
    else:
        channel = []
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
        "-protocol_whitelist",
        "tcp,udp,rtp,rtsp" if rtsp else "srt,udp",
        "-f",
        "rtsp" if rtsp else "mpegts",
        *args,
        "-i",
        source.url,
        "-map",
        "0:a:0",
        *channel,
        "-ac",
        "1",
        "-ar",
        "16000",
        "-f",
        "s16le",
        "pipe:1",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    assert proc.stdout
    try:
        while True:
            try:
                yield await asyncio.wait_for(proc.stdout.readexactly(3200), 15)
            except asyncio.IncompleteReadError as exc:
                if exc.partial and len(exc.partial) % 2 == 0:
                    yield exc.partial
                return
    finally:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        await proc.communicate()


async def pull(
    manager: CaptureManager, sid: UUID, state: CaptureState, source: Source
) -> None:
    try:
        while not state.retired and not state.finishing:
            async with aclosing(frames(source)) as audio:
                while True:
                    try:
                        data = await anext(audio)
                    except (StopAsyncIteration, OSError) as exc:
                        state.stream_issue = issue(exc, state.pcm.received_samples > 0)
                        break
                    async with (
                        state.feed_lock,
                        AsyncSession(manager.engine) as db,
                        db.begin(),
                    ):
                        row = (
                            await db.execute(
                                select(LiveSession, User)
                                .join(User, User.id == LiveSession.host_id)
                                .where(LiveSession.id == sid)
                                .with_for_update(read=True)
                            )
                        ).one()
                        item, host = row
                        if item.status != "live" or state.retired or state.finishing:
                            return
                        if (
                            host.status != "active"
                            or host.must_change_password
                            or host.role != "admin"
                        ):
                            await manager.abort(sid, "FORBIDDEN")
                            return
                        state.stream_status = "receiving"
                        state.stream_issue = None
                        await state.ingest(
                            data, monotonic(), save_audio=item.save_audio
                        )
            state.stream_status = "reconnecting"
            await asyncio.sleep(RETRY_SECONDS)
    except Exception:
        # URLs may contain credentials. Never include ffmpeg arguments in logs.
        await manager.abort(sid, "STREAM_CAPTURE_FAILED")
