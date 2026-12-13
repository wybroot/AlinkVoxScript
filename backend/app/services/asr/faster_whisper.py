"""Lazy, offline faster-whisper adapter; native decoding stays off the event loop."""

import importlib
import math
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.errors import AppError, ErrorCode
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

# M1 uses one worker process. M2/M4 add arbitration across gateway/worker processes.
_inference_lock = threading.Lock()


class FasterWhisperConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    model: str = Field(default="large-v3", pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]*$")
    compute_type: Literal["int8", "float16", "float32", "int8_float16"] | None = None
    cpu_threads: int = Field(default=4, ge=1, le=64)


def load_model(path: Path, *, device: str, compute_type: str, cpu_threads: int) -> Any:
    required = ("model.bin", "config.json", "tokenizer.json")
    if not all((path / name).is_file() for name in required) or not any(
        (path / name).is_file() for name in ("vocabulary.txt", "vocabulary.json")
    ):
        # Upstream's missing-tokenizer fallback can otherwise contact the Hub even
        # with local_files_only=True. Require the complete local bundle first.
        raise unavailable()
    factory = importlib.import_module("faster_whisper").WhisperModel
    return factory(
        str(path),
        device=device,
        compute_type=compute_type,
        cpu_threads=cpu_threads,
        num_workers=1,
        local_files_only=True,
    )


class FasterWhisperEngine:
    name = "faster_whisper"
    capabilities = frozenset(
        {Capability.TIMESTAMPS, Capability.LANGUAGES, Capability.HOTWORDS}
    )

    def __init__(
        self,
        config: FasterWhisperConfig,
        *,
        model_dir: Path,
        device: Literal["cpu", "cuda"],
        model_factory: Callable[..., Any] = load_model,
    ) -> None:
        self.config = config
        self.device = device
        self.model_path = model_dir / config.model
        self.compute_type = config.compute_type or (
            "int8" if device == "cpu" else "float16"
        )
        self._factory = model_factory
        self._model: Any = None

    def ensure_loaded(self) -> None:
        with _inference_lock:
            self._load()

    def _load(self) -> None:
        if not self.model_path.is_dir():
            raise unavailable()
        if self._model is None:
            self._model = self._factory(
                self.model_path,
                device=self.device,
                compute_type=self.compute_type,
                cpu_threads=self.config.cpu_threads,
            )

    async def transcribe(
        self,
        audio: AudioRef,
        *,
        language: str,
        diarize: bool = False,
        context_prompt: str | None = None,
    ) -> TranscriptResult:
        validate_request(language, diarize)

        def recognize(stopped: threading.Event) -> TranscriptResult:
            duration = wav_duration(audio)
            with _inference_lock:
                if stopped.is_set():
                    return TranscriptResult(language=language, duration_ms=duration)
                try:
                    self._load()
                    if language not in self._model.supported_languages:
                        raise AppError(
                            ErrorCode.VALIDATION_ERROR, "此模型不支持指定语言"
                        )
                    # Bound short-window decoding: repeated context can trigger
                    # a long fallback loop and starve subsequent live speech.
                    live_options: dict[str, Any] = {}
                    context_prompt_local = context_prompt
                    if audio.live:
                        live_options = {
                            "temperature": 0.0,
                            "no_repeat_ngram_size": 4,
                            "max_new_tokens": min(192, 24 + duration // 60),
                        }
                        if context_prompt:
                            # The live pipeline separates finals with a Chinese
                            # full stop. Avoid priming English with that token.
                            context_prompt_local = context_prompt[-96:]
                            if language == "en":
                                context_prompt_local = context_prompt_local.replace(
                                    "。", " "
                                )
                    if audio.live and audio.hotwords:
                        live_options["hotwords"] = audio.hotwords
                    native, _ = self._model.transcribe(
                        str(audio.path),
                        language=language,
                        initial_prompt=context_prompt_local,
                        beam_size=1 if audio.live else 5,
                        vad_filter=True,
                        chunk_length=30,
                        word_timestamps=False,
                        **live_options,
                    )
                    segments = []
                    for segment in native:
                        if stopped.is_set():
                            break
                        if not all(
                            math.isfinite(value)
                            for value in (
                                segment.start,
                                segment.end,
                                segment.avg_logprob,
                            )
                        ):
                            raise ValueError("Invalid model output")
                        start = max(0, round(segment.start * 1000))
                        end = min(duration, round(segment.end * 1000))
                        text = segment.text.strip()
                        if audio.on_progress is not None:
                            audio.on_progress(min(duration, end), duration)
                        if text and end > start:
                            segments.append(
                                ASRSegment(
                                    start_ms=start,
                                    end_ms=end,
                                    text=text,
                                    confidence=min(1.0, math.exp(segment.avg_logprob)),
                                )
                            )
                    return TranscriptResult(
                        language=language,
                        duration_ms=duration,
                        segments=tuple(segments),
                    )
                except AppError:
                    raise
                except Exception:
                    raise unavailable() from None

        return await run_blocking(recognize)

    def stream_session(self, cfg: StreamConfig) -> StreamSession:
        raise unavailable()
