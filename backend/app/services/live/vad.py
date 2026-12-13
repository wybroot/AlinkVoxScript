"""Streaming Silero state and deterministic sample-based speech cuts."""

import importlib
import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

import numpy as np

from app.services.live.buffer import SAMPLE_RATE, PCMFrame

VAD_SAMPLES = 512
MIN_SPEECH_SAMPLES = SAMPLE_RATE
CUT_SILENCE_SAMPLES = SAMPLE_RATE // 2
MAX_SEGMENT_SAMPLES = SAMPLE_RATE * 12


class VADUnavailable(Exception):
    pass


class SpeechDetector(Protocol):
    def predict(self, pcm: bytes) -> float: ...


class SileroDetector:
    """Share the stateless ONNX session, never recurrent cells between captures."""

    def __init__(self) -> None:
        self._session: Any = None
        self._h = np.zeros((1, 1, 128), dtype=np.float32)
        self._c = np.zeros((1, 1, 128), dtype=np.float32)
        self._context = np.zeros((1, 64), dtype=np.float32)

    def predict(self, pcm: bytes) -> float:
        if len(pcm) != VAD_SAMPLES * 2:
            raise ValueError("Silero requires 512 S16LE samples")
        try:
            if self._session is None:
                # Pinned faster-whisper ships the MIT-licensed v6 ONNX asset;
                # get_vad_model caches its CPU-only inference session offline.
                module = importlib.import_module("faster_whisper.vad")
                self._session = module.get_vad_model().session
            audio = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
            audio /= np.float32(32768)
            input_audio = np.concatenate((self._context, audio.reshape(1, -1)), axis=1)
            output, h, c = self._session.run(
                None, {"input": input_audio, "h": self._h, "c": self._c}
            )
            probability = float(np.asarray(output).reshape(-1)[0])
            if (
                not math.isfinite(probability)
                or not 0 <= probability <= 1
                or np.shape(h) != (1, 1, 128)
                or np.shape(c) != (1, 1, 128)
            ):
                raise ValueError("Invalid VAD output")
            self._h, self._c = h, c
            self._context = audio[-64:].reshape(1, 64).copy()
            return probability
        except Exception:
            raise VADUnavailable("VAD inference unavailable") from None


@dataclass(frozen=True)
class SpeechCut:
    start_sample: int
    end_sample: int
    pcm: bytes
    speech_samples: int
    forced: bool

    @property
    def start_ms(self) -> int:
        return self.start_sample * 1000 // SAMPLE_RATE

    @property
    def end_ms(self) -> int:
        return self.end_sample * 1000 // SAMPLE_RATE


class StreamingSegmenter:
    def __init__(self, detector: SpeechDetector | None = None) -> None:
        self.detector = detector or SileroDetector()
        self.max_samples = MAX_SEGMENT_SAMPLES
        self._pending = bytearray()
        self._segment = bytearray()
        self._start: int | None = None
        self._speech = 0
        self._silence = 0
        self.received_samples = 0
        self.processed_samples = 0
        self.cut_count = 0
        self.last_cut: SpeechCut | None = None
        self._flushed = False

    @property
    def buffered_samples(self) -> int:
        return len(self._segment) // 2

    def _consume(self, pcm: bytes, probability: float) -> SpeechCut | None:
        if not math.isfinite(probability) or not 0 <= probability <= 1:
            raise VADUnavailable("Invalid VAD probability")
        samples = len(pcm) // 2
        speech = probability >= 0.5
        if speech and self._start is None:
            self._start = self.processed_samples
        self.processed_samples += samples
        if self._start is None:
            return None  # Pure leading silence doesn't allocate a segment.
        self._segment.extend(pcm)
        self._speech += samples if speech else 0
        self._silence = 0 if speech else self._silence + samples
        forced = self.buffered_samples >= self.max_samples
        quiet_cut = (
            self._speech >= MIN_SPEECH_SAMPLES and self._silence >= CUT_SILENCE_SAMPLES
        )
        if quiet_cut or forced:
            return self._cut(forced=forced and not quiet_cut)
        return None

    def _cut(self, *, forced: bool) -> SpeechCut:
        assert self._start is not None
        cut = SpeechCut(
            self._start,
            self.processed_samples,
            bytes(self._segment),
            self._speech,
            forced,
        )
        self._segment.clear()
        self._start, self._speech, self._silence = None, 0, 0
        self.cut_count += 1
        self.last_cut = cut  # One bounded cut; M2-4 consumes returned cuts for ASR.
        return cut

    def feed(self, frames: Sequence[PCMFrame]) -> list[SpeechCut]:
        if self._flushed:
            raise ValueError("Segmenter already flushed")
        cuts: list[SpeechCut] = []
        for frame in frames:
            if frame.start_sample != self.received_samples or len(frame.pcm) % 2:
                raise ValueError("Non-contiguous S16LE audio")
            self.received_samples += len(frame.pcm) // 2
            self._pending.extend(frame.pcm)
            while len(self._pending) >= VAD_SAMPLES * 2:
                window = bytes(self._pending[: VAD_SAMPLES * 2])
                del self._pending[: VAD_SAMPLES * 2]
                self._window(window, self.detector.predict(window), cuts)
        return cuts

    def _window(self, window: bytes, probability: float, cuts: list[SpeechCut]) -> None:
        # 15 seconds isn't a multiple of the model's 512-sample block.
        while window:
            size = (self.max_samples - self.buffered_samples) * 2
            cut = self._consume(window[:size], probability)
            if cut is not None:
                cuts.append(cut)
            window = window[size:]

    def flush(self) -> list[SpeechCut]:
        if self._flushed:
            return []
        self._flushed = True
        cuts: list[SpeechCut] = []
        if self._pending:
            tail = bytes(self._pending)
            self._pending.clear()
            padded = tail.ljust(VAD_SAMPLES * 2, b"\0")
            self._window(tail, self.detector.predict(padded), cuts)
        if self._start is not None:
            cuts.append(self._cut(forced=False))
        return cuts
