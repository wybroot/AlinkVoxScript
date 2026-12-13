"""FunASR WebSocket recognition of bounded M2 live windows."""

import asyncio
import json
import wave
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator
from websockets.asyncio.client import connect
from websockets.typing import Subprotocol

from app.core.errors import AppError, ErrorCode
from app.services.asr.base import (
    ASRSegment,
    AudioRef,
    Capability,
    StreamConfig,
    StreamSession,
    TranscriptResult,
    unavailable,
    validate_request,
    wav_duration,
)


class FunASRConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    base_url: str = Field(max_length=1024)
    hotwords: dict[str, int] = Field(default_factory=dict, max_length=100)

    @field_validator("base_url")
    @classmethod
    def endpoint(cls, value: str) -> str:
        url = urlsplit(value)
        if (
            url.scheme not in {"ws", "wss"}
            or not url.hostname
            or url.port == 0
            or url.username is not None
            or url.query
            or url.fragment
            or any(ord(c) <= 32 for c in value)
        ):
            raise ValueError("需要不带凭据的 WebSocket 地址")
        return value

    @field_validator("hotwords")
    @classmethod
    def words(cls, value: dict[str, int]) -> dict[str, int]:
        if any(
            not word.strip() or len(word) > 64 or not 1 <= score <= 100
            for word, score in value.items()
        ):
            raise ValueError("热词或权重无效")
        return value


class FunASREngine:
    name = "funasr"
    capabilities = frozenset({Capability.HOTWORDS})

    def __init__(self, config: FunASRConfig):
        self.config = config

    async def recognize(self, pcm: bytes) -> str:
        # M2 already schedules previews and final cuts. Use a separate request
        # per window so decoder state cannot leak across overlapping revisions.
        header = {
            "mode": "offline",
            "wav_name": "window",
            "wav_format": "pcm",
            "audio_fs": 16000,
            "is_speaking": True,
            "itn": True,
        }
        if self.config.hotwords:
            header["hotwords"] = json.dumps(self.config.hotwords, ensure_ascii=False)
        try:
            async with (
                asyncio.timeout(15),
                connect(
                    self.config.base_url,
                    subprotocols=[Subprotocol("binary")],
                    proxy=None,
                    open_timeout=4,
                    close_timeout=1,
                    max_size=262144,
                ) as ws,
            ):
                await ws.send(json.dumps(header))
                for start in range(0, len(pcm), 32000):
                    await ws.send(pcm[start : start + 32000])
                await ws.send('{"is_speaking":false}')
                reply = json.loads(await ws.recv())
                if (
                    reply.get("mode") != "offline"
                    or reply.get("is_final") is not True
                    or not isinstance(reply.get("text"), str)
                ):
                    raise unavailable()
                return str(reply["text"]).strip()
        except Exception:
            raise unavailable() from None

    async def transcribe(
        self,
        audio: AudioRef,
        *,
        language: str,
        diarize: bool = False,
        context_prompt: str | None = None,
    ) -> TranscriptResult:
        validate_request(language, diarize)
        duration = wav_duration(audio)
        if not audio.live or duration > 60000:
            raise AppError(ErrorCode.VALIDATION_ERROR, "FunASR 仅支持实时窗口")
        with wave.open(str(audio.path), "rb") as source:
            pcm = source.readframes(source.getnframes())
        text = await self.recognize(pcm)
        segments = (ASRSegment(start_ms=0, end_ms=duration, text=text),) if text else ()
        return TranscriptResult(
            language=language, duration_ms=duration, segments=segments
        )

    def stream_session(self, cfg: StreamConfig) -> StreamSession:
        raise NotImplementedError("M2 manages streaming windows")
