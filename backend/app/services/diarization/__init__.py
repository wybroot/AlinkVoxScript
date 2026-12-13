"""Align local pyannote tracks to ordered ASR segments."""

import asyncio
import os
from pathlib import Path
from typing import Protocol

from pydantic import TypeAdapter

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode

Turn = tuple[int, int, str]


class TimedSegment(Protocol):
    @property
    def start_ms(self) -> int: ...

    @property
    def end_ms(self) -> int: ...


def align(segments: tuple[TimedSegment, ...], turns: list[Turn]) -> list[str | None]:
    # Union overlapping turns per speaker before measuring coverage.
    tracks: dict[str, list[tuple[int, int]]] = {}
    for start, end, name in sorted(turns):
        if end <= start:
            continue
        spans = tracks.setdefault(name, [])
        if spans and start <= spans[-1][1]:
            spans[-1] = (spans[-1][0], max(end, spans[-1][1]))
        else:
            spans.append((start, end))
    labels: list[str | None] = []
    cursor = dict.fromkeys(tracks, 0)
    for segment in segments:
        left, right = segment.start_ms, segment.end_ms
        winner = None
        best = 0
        for number, (name, spans) in enumerate(tracks.items(), 1):
            i = cursor[name]
            while i < len(spans) and spans[i][1] <= left:
                i += 1
            cursor[name] = i
            covered = 0
            while i < len(spans) and spans[i][0] < right:
                start, end = spans[i]
                covered += min(right, end) - max(left, start)
                i += 1
            if covered > best:
                best, winner = covered, f"speaker_{number}"
            elif covered == best:
                winner = None
        labels.append(winner if best * 2 > right - left else None)
    return labels


def config_path(settings: Settings) -> Path:
    path = settings.whisper_model_dir / "pyannote/config.yaml"
    if not path.is_file():
        raise AppError(
            ErrorCode.ENGINE_UNAVAILABLE,
            "未配置说话人分离模型",
            {"feature": "diarization"},
        )
    return path


async def detect(settings: Settings, wav: Path) -> list[Turn]:
    config = config_path(settings)
    try:
        process = await asyncio.create_subprocess_exec(
            str(settings.pyannote_python),
            str(Path(__file__).with_name("infer.py")),
            str(config),
            str(wav),
            settings.asr_device,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env={**os.environ, "HF_HUB_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1"},
        )
        try:
            stdout, _ = await process.communicate()
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
        if process.returncode:
            raise ValueError
        return TypeAdapter(list[Turn]).validate_json(stdout, strict=True)
    except (OSError, ValueError):
        raise AppError(ErrorCode.ENGINE_UNAVAILABLE, "说话人分离失败") from None
