"""Deterministic test engine: silence, PCM markers, delay and context correction."""

import asyncio
import struct
import threading
import wave

from pydantic import BaseModel, ConfigDict, Field

from app.services.asr.base import (
    ASRSegment,
    AudioRef,
    Capability,
    StreamConfig,
    StreamSession,
    TranscriptResult,
    run_blocking,
    unavailable,
    validate_request,
    wav_duration,
)


class MockConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    delay_seconds: float = Field(default=0, ge=0, le=60, allow_inf_nan=False)
    force_revise: bool = False


class MockASREngine:
    name = "mock_asr"
    capabilities = frozenset({Capability.TIMESTAMPS, Capability.LANGUAGES})

    def __init__(self, config: MockConfig | None = None) -> None:
        self.config = config or MockConfig()

    async def transcribe(
        self,
        audio: AudioRef,
        *,
        language: str,
        diarize: bool = False,
        context_prompt: str | None = None,
    ) -> TranscriptResult:
        validate_request(language, diarize)
        await asyncio.sleep(self.config.delay_seconds)

        def recognize(stopped: threading.Event) -> TranscriptResult:
            duration = wav_duration(audio)
            segments: list[ASRSegment] = []
            with wave.open(str(audio.path), "rb") as source:
                start = 0
                while chunk := source.readframes(16000):
                    if stopped.is_set():
                        break
                    if any(chunk):
                        marker = struct.unpack_from("<h", chunk)[0]
                        text = (
                            "This is a test."
                            if marker == 2000
                            else "今天讨论转写系统。"
                        )
                        if self.config.force_revise and context_prompt:
                            text = "今天讨论语音转写系统的架构。"
                        segments.append(
                            ASRSegment(
                                start_ms=start,
                                end_ms=min(start + 1000, duration),
                                text=text,
                                confidence=1,
                            )
                        )
                    start += 1000
                    if audio.on_progress is not None:
                        audio.on_progress(min(start, duration), duration)
            return TranscriptResult(
                language=language, duration_ms=duration, segments=tuple(segments)
            )

        return await run_blocking(recognize)

    def stream_session(self, cfg: StreamConfig) -> StreamSession:
        raise unavailable()
