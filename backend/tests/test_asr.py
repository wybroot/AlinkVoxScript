import asyncio
import math
import threading
import time
import wave
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.services.asr.base import (
    ASREngine,
    ASRSegment,
    AudioRef,
    Capability,
    StreamConfig,
    TranscriptResult,
    wav_duration,
)
from app.services.asr.faster_whisper import (
    FasterWhisperConfig,
    FasterWhisperEngine,
    load_model,
)
from app.services.asr.mock import MockASREngine, MockConfig
from app.services.asr.registry import build_engine
from tests.utils.pcm import make_silence, make_speech_like


@pytest.fixture
def audio(tmp_path: Path) -> AudioRef:
    path = tmp_path / "arbitrary-name.wav"
    with wave.open(str(path), "wb") as output:
        output.setparams((1, 2, 16000, 0, "NONE", "NONE"))
        output.writeframes(
            make_speech_like(1000)
            + make_silence(1000)
            + make_speech_like(500, marker=2000)
        )
    return AudioRef(path)


def native(start: float, end: float, text: str, logprob: float = -0.5) -> Any:
    return SimpleNamespace(start=start, end=end, text=text, avg_logprob=logprob)


def adapter(
    tmp_path: Path, factory: Any, *, device: str = "cpu"
) -> FasterWhisperEngine:
    (tmp_path / "large-v3").mkdir(exist_ok=True)
    return FasterWhisperEngine(
        FasterWhisperConfig(),
        model_dir=tmp_path,
        device=device,  # type: ignore[arg-type]
        model_factory=factory,
    )


async def test_mock_markers_silence_context_and_immutable_result(
    audio: AudioRef,
) -> None:
    engine = MockASREngine()
    assert isinstance(engine, ASREngine)
    result = await engine.transcribe(audio, language="zh", context_prompt="previous")
    assert result.duration_ms == 2500 and result.language == "zh"
    assert [(s.start_ms, s.end_ms, s.text) for s in result.segments] == [
        (0, 1000, "今天讨论转写系统。"),
        (2000, 2500, "This is a test."),
    ]
    assert result.text == "今天讨论转写系统。This is a test."
    assert all(s.confidence == 1 and s.speaker_label is None for s in result.segments)
    revised = await MockASREngine(MockConfig(force_revise=True)).transcribe(
        audio, language="zh", context_prompt="上一段确认文本"
    )
    assert revised.segments[0].text == "今天讨论语音转写系统的架构。"
    with pytest.raises(ValidationError):
        result.duration_ms = 1
    with wave.open(str(audio.path), "wb") as output:
        output.setparams((1, 2, 16000, 0, "NONE", "NONE"))
        output.writeframes(make_silence(3000))
    silent = await engine.transcribe(audio, language="en")
    assert silent.duration_ms == 3000 and silent.text == "" and not silent.segments


async def test_mock_delay_cancel_keeps_event_loop_responsive(audio: AudioRef) -> None:
    engine = MockASREngine(MockConfig(delay_seconds=1))
    started = time.monotonic()
    task = asyncio.create_task(engine.transcribe(audio, language="zh"))
    await asyncio.sleep(0.02)
    assert not task.done() and time.monotonic() - started < 0.5
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.parametrize(
    "language,diarize", [("", False), ("auto", False), (" zh", False), ("zh", True)]
)
async def test_explicit_language_and_capability_validation(
    audio: AudioRef, language: str, diarize: bool
) -> None:
    with pytest.raises(AppError) as error:
        await MockASREngine().transcribe(audio, language=language, diarize=diarize)
    assert error.value.code == ErrorCode.VALIDATION_ERROR


@pytest.mark.parametrize(
    "kind", ["missing", "text", "stereo", "rate", "width", "empty", "truncated"]
)
def test_normalized_input_only(audio: AudioRef, kind: str) -> None:
    if kind == "missing":
        audio.path.unlink()
    elif kind == "text":
        audio.path.write_text("not audio")
    elif kind == "truncated":
        audio.path.write_bytes(audio.path.read_bytes()[:-100])
    else:
        with wave.open(str(audio.path), "wb") as output:
            output.setparams(
                (
                    2 if kind == "stereo" else 1,
                    1 if kind == "width" else 2,
                    8000 if kind == "rate" else 16000,
                    0,
                    "NONE",
                    "NONE",
                )
            )
            output.writeframes(b"" if kind == "empty" else make_silence(100))
    with pytest.raises(AppError) as error:
        wav_duration(audio)
    assert error.value.code == ErrorCode.FILE_FORMAT_UNSUPPORTED


async def test_faster_whisper_lazy_load_options_conversion_and_reuse(
    audio: AudioRef, tmp_path: Path
) -> None:
    loads, options = [], []

    class Model:
        supported_languages = ["zh", "en"]

        def transcribe(self, path: str, **kwargs: Any) -> Any:
            assert path == str(audio.path)
            options.append(kwargs)
            return iter(
                [
                    native(-0.1, 1.2344, " 中文。 "),
                    native(1.25, 4, "English."),
                    native(2, 2, "bad"),
                    native(2, 2.4, " "),
                ]
            ), None

    def factory(path: Path, **kwargs: Any) -> Model:
        loads.append((path, kwargs))
        return Model()

    engine = adapter(tmp_path, factory)
    assert not loads and Capability.STREAMING not in engine.capabilities
    result = await engine.transcribe(audio, language="zh", context_prompt="上下文")
    assert [(s.start_ms, s.end_ms, s.text) for s in result.segments] == [
        (0, 1234, "中文。"),
        (1250, 2500, "English."),
    ]
    assert result.segments[0].confidence == pytest.approx(math.exp(-0.5))
    await engine.transcribe(audio, language="en")
    assert len(loads) == 1 and loads[0][1] == {
        "device": "cpu",
        "compute_type": "int8",
        "cpu_threads": 4,
    }
    assert options[0] == {
        "language": "zh",
        "initial_prompt": "上下文",
        "beam_size": 5,
        "vad_filter": True,
        "chunk_length": 30,
        "word_timestamps": False,
    }
    assert options[1]["language"] == "en" and options[1]["initial_prompt"] is None
    await engine.transcribe(
        AudioRef(audio.path, live=True),
        language="en",
        context_prompt="x" * 200 + "。test",
    )
    assert options[2]["initial_prompt"] == "x" * 91 + " test"
    assert options[2]["max_new_tokens"] == 65 and options[2]["beam_size"] == 1
    assert options[2]["no_repeat_ngram_size"] == 4 and options[2]["temperature"] == 0
    assert adapter(tmp_path, factory, device="cuda").compute_type == "float16"


async def test_model_loading_and_iteration_errors_are_safe(
    audio: AudioRef, tmp_path: Path
) -> None:
    calls = []

    def broken(*args: Any, **kwargs: Any) -> None:
        calls.append(True)
        raise RuntimeError("private-model-path-and-token")

    missing = FasterWhisperEngine(
        FasterWhisperConfig(model="absent"),
        model_dir=tmp_path,
        device="cpu",
        model_factory=broken,
    )
    for engine in (missing, adapter(tmp_path, broken)):
        with pytest.raises(AppError) as error:
            await engine.transcribe(audio, language="zh")
        assert error.value.code == ErrorCode.ENGINE_UNAVAILABLE
        assert "private" not in str(error.value)
    assert len(calls) == 1

    class Model:
        supported_languages = ["en"]

        def transcribe(self, *args: Any, **kwargs: Any) -> Any:
            def segments() -> Any:
                yield native(0, 1, "first")
                raise RuntimeError("secret-native-error")

            return segments(), None

    engine = adapter(tmp_path, lambda *a, **kw: Model())
    with pytest.raises(AppError) as error:
        await engine.transcribe(audio, language="zh")
    assert error.value.code == ErrorCode.VALIDATION_ERROR
    with pytest.raises(AppError) as error:
        await engine.transcribe(audio, language="en")
    assert error.value.code == ErrorCode.ENGINE_UNAVAILABLE


async def test_native_inference_serializes_and_cancel_waits_for_release(
    audio: AudioRef, tmp_path: Path
) -> None:
    entered, release = threading.Event(), threading.Event()
    calls: list[str] = []

    class Model:
        supported_languages = ["en"]

        def transcribe(self, *args: Any, **kwargs: Any) -> Any:
            calls.append("decode")
            entered.set()
            assert release.wait(5)
            return iter([native(0, 1, "late")]), None

    engine = adapter(tmp_path, lambda *a, **kw: Model())
    first = asyncio.create_task(engine.transcribe(audio, language="en"))
    assert await asyncio.to_thread(entered.wait, 3)
    second = asyncio.create_task(engine.transcribe(audio, language="en"))
    await asyncio.sleep(0.02)
    second.cancel()
    first.cancel()
    await asyncio.sleep(0.02)
    assert not first.done() and not second.done() and calls == ["decode"]
    first.cancel()
    second.cancel()
    await asyncio.sleep(0.02)
    assert not first.done() and not second.done()
    release.set()
    for task in (first, second):
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 3)
    assert calls == ["decode"]
    assert (await engine.transcribe(audio, language="en")).text == "late"


async def test_cancel_does_not_mask_native_failure(
    audio: AudioRef, tmp_path: Path
) -> None:
    entered, release = threading.Event(), threading.Event()

    def broken(*args: Any, **kwargs: Any) -> None:
        entered.set()
        assert release.wait(5)
        raise RuntimeError("hidden")

    task = asyncio.create_task(
        adapter(tmp_path, broken).transcribe(audio, language="en")
    )
    assert await asyncio.to_thread(entered.wait, 3)
    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task


def test_registry_rejects_unknown_and_invalid_config(settings: Settings) -> None:
    mock = build_engine("mock_asr", {"force_revise": True}, settings)
    local = build_engine("faster_whisper", {}, settings)
    assert isinstance(mock, ASREngine) and isinstance(local, ASREngine)
    assert isinstance(local, FasterWhisperEngine) and local._model is None
    for provider, config, code in [
        ("unknown", {}, ErrorCode.ENGINE_UNAVAILABLE),
        ("mock_asr", {"delay_seconds": -1}, ErrorCode.VALIDATION_ERROR),
        ("faster_whisper", {"model": "../../escape"}, ErrorCode.VALIDATION_ERROR),
        ("faster_whisper", {"unknown": "secret"}, ErrorCode.VALIDATION_ERROR),
    ]:
        with pytest.raises(AppError) as error:
            build_engine(provider, config, settings)
        assert error.value.code == code and "secret" not in str(error.value)
    for engine in (mock, local):
        with pytest.raises(AppError) as error:
            engine.stream_session(StreamConfig(language="zh"))
        assert error.value.code == ErrorCode.ENGINE_UNAVAILABLE


def test_result_timeline_invariants() -> None:
    for kwargs in [
        {"start_ms": 100, "end_ms": 10, "text": "x"},
        {"start_ms": 0, "end_ms": 10, "text": "x", "confidence": float("nan")},
    ]:
        with pytest.raises(ValidationError):
            ASRSegment.model_validate(kwargs)
    for spans in [[(0, 101)], [(20, 30), (10, 20)]]:
        with pytest.raises(ValidationError):
            TranscriptResult(
                language="en",
                duration_ms=100,
                segments=tuple(
                    ASRSegment(start_ms=a, end_ms=b, text="x") for a, b in spans
                ),
            )


def test_loader_never_downloads(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls = []

    def factory(*args: Any, **kwargs: Any) -> object:
        calls.append((args, kwargs))
        return object()

    monkeypatch.setattr(
        "app.services.asr.faster_whisper.importlib.import_module",
        lambda name: SimpleNamespace(WhisperModel=factory),
    )
    with pytest.raises(AppError) as error:
        load_model(tmp_path, device="cpu", compute_type="int8", cpu_threads=2)
    assert error.value.code == ErrorCode.ENGINE_UNAVAILABLE and not calls
    for name in ("model.bin", "config.json", "tokenizer.json", "vocabulary.txt"):
        (tmp_path / name).touch()
    load_model(tmp_path, device="cpu", compute_type="int8", cpu_threads=2)
    assert calls == [
        (
            (str(tmp_path),),
            {
                "device": "cpu",
                "compute_type": "int8",
                "cpu_threads": 2,
                "num_workers": 1,
                "local_files_only": True,
            },
        )
    ]


@pytest.mark.parametrize("field", ["start", "end", "avg_logprob"])
async def test_invalid_native_output_is_safe(
    audio: AudioRef, tmp_path: Path, field: str
) -> None:
    segment = native(0, 1, "x")
    setattr(segment, field, float("nan"))
    model = SimpleNamespace(
        supported_languages=["en"], transcribe=lambda *a, **kw: (iter([segment]), None)
    )
    with pytest.raises(AppError) as error:
        await adapter(tmp_path, lambda *a, **kw: model).transcribe(audio, language="en")
    assert error.value.code == ErrorCode.ENGINE_UNAVAILABLE
