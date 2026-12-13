"""A5-2: compare both engines on the same annotated 16 kHz live cuts."""

import argparse
import asyncio
import json
from math import ceil
from pathlib import Path
from time import perf_counter

from app.core.config import get_settings
from app.services.asr.base import ASREngine, AudioRef
from app.services.asr.registry import build_engine
from tests.eval.wer import score


async def measure(
    engine: ASREngine, cuts: list[tuple[AudioRef, str]], language: str
) -> dict[str, float]:
    await engine.transcribe(cuts[0][0], language=language)
    latencies = []
    errors = tokens = 0
    for audio, reference in cuts:
        start = perf_counter()
        result = await engine.transcribe(audio, language=language)
        latencies.append((perf_counter() - start) * 1000)
        stats = score(reference, result.text)
        errors += int(stats["errors"])
        tokens += int(stats["reference_tokens"])
    latencies.sort()
    return {
        "cuts": len(cuts),
        "wer": errors / tokens,
        "p50_ms": latencies[ceil(0.5 * len(cuts)) - 1],
        "p95_ms": latencies[ceil(0.95 * len(cuts)) - 1],
    }


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--funasr", required=True)
    parser.add_argument("--model", default="large-v3")
    parser.add_argument("--language", default="zh")
    args = parser.parse_args()
    cuts = [
        (AudioRef(path, live=True), path.with_suffix(".txt").read_text(encoding="utf8"))
        for path in sorted(args.dataset.glob("*.wav"))
    ]
    if not cuts:
        parser.error("未找到评测音频")
    settings = get_settings()
    report = {}
    for provider, config in [
        ("faster_whisper", {"model": args.model}),
        ("funasr", {"base_url": args.funasr}),
    ]:
        report[provider] = await measure(
            build_engine(provider, config, settings), cuts, args.language
        )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
