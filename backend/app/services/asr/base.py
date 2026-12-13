"""Internal ASR contract: normalized temporary WAV in, millisecond segments out."""

import asyncio
import threading
import wave
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.errors import AppError, ErrorCode


class Capability(StrEnum):
    TIMESTAMPS = "timestamps"
    DIARIZATION = "diarization"
    STREAMING = "streaming"
    LANGUAGES = "languages"
    HOTWORDS = "hotwords"
    WORD_TIMESTAMPS = "word_timestamps"


@dataclass(frozen=True)
class AudioRef:
    # A temporary output of normalized_original; never an arbitrary URL/object key.
    path: Path
    on_progress: Callable[[int, int], None] | None = None
    live: bool = False
    hotwords: str | None = None


class ASRSegment(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    text: str = Field(min_length=1)
    speaker_label: str | None = None
    confidence: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)

    @model_validator(mode="after")
    def ordered(self) -> "ASRSegment":
        if self.end_ms <= self.start_ms:
            raise ValueError("Segment end must follow start")
        return self


class TranscriptResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    language: str = Field(min_length=1)
    duration_ms: int = Field(ge=0)
    segments: tuple[ASRSegment, ...] = ()

    @property
    def text(self) -> str:
        return "".join(segment.text for segment in self.segments)

    @model_validator(mode="after")
    def timeline(self) -> "TranscriptResult":
        previous = -1
        for segment in self.segments:
            if segment.start_ms < previous or segment.end_ms > self.duration_ms:
                raise ValueError("Invalid result timeline")
            previous = segment.start_ms
        return self


@dataclass(frozen=True)
class StreamConfig:
    language: str
    diarize: bool = False


class StreamSession(Protocol):
    async def feed(self, pcm: bytes) -> TranscriptResult: ...

    async def finish(self) -> TranscriptResult: ...


@runtime_checkable
class ASREngine(Protocol):
    name: str
    capabilities: frozenset[Capability]

    async def transcribe(
        self,
        audio: AudioRef,
        *,
        language: str,
        diarize: bool = False,
        context_prompt: str | None = None,
    ) -> TranscriptResult: ...

    def stream_session(self, cfg: StreamConfig) -> StreamSession: ...


def unavailable() -> AppError:
    return AppError(ErrorCode.ENGINE_UNAVAILABLE, "识别引擎不可用")


def validate_request(language: str, diarize: bool) -> None:
    if not language or language == "auto" or language != language.strip():
        raise AppError(ErrorCode.VALIDATION_ERROR, "请显式指定识别语言")
    if diarize:
        raise AppError(ErrorCode.VALIDATION_ERROR, "此引擎不支持说话人分离")


def wav_duration(audio: AudioRef) -> int:
    try:
        with wave.open(str(audio.path), "rb") as source:
            if (
                source.getnchannels() != 1
                or source.getsampwidth() != 2
                or source.getframerate() != 16000
                or source.getnframes() == 0
            ):
                raise ValueError("Expected normalized PCM WAV")
            frames = source.getnframes()
            source.setpos(frames - 1)
            if len(source.readframes(1)) != 2:
                raise ValueError("Truncated PCM WAV")
            return max(1, (frames * 1000 + 15999) // 16000)
    except (OSError, EOFError, ValueError, wave.Error):
        raise AppError(
            ErrorCode.FILE_FORMAT_UNSUPPORTED, "识别输入必须为单声道 16kHz PCM WAV"
        ) from None


T = TypeVar("T")


async def run_blocking(operation: Callable[[threading.Event], T]) -> T:
    """Wait for native inference to release input/model before leaving on cancel."""
    stopped = threading.Event()
    task = asyncio.create_task(asyncio.to_thread(operation, stopped))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        stopped.set()
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                # A second shutdown/timeout cancellation must not orphan native
                # inference while the caller cleans its temporary WAV.
                continue
            except Exception:
                break
        if not task.cancelled():
            task.exception()
        raise
