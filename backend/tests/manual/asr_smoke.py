"""Manual, offline native-model smoke. Not part of deterministic CI tests."""

import argparse
import asyncio
import json
import time
from pathlib import Path

from app.core.config import get_settings
from app.services.asr.base import AudioRef
from app.services.asr.registry import build_engine
from app.services.media import normalized


async def main() -> None:
    parser = argparse.ArgumentParser(description="离线 ASR 真模型本机验证")
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--model", default="large-v3")
    parser.add_argument("--language", default="zh")
    parser.add_argument("--expect", default="")
    args = parser.parse_args()
    settings = get_settings()
    engine = build_engine("faster_whisper", {"model": args.model}, settings)
    started = time.monotonic()
    async with normalized(args.audio, settings.storage_dir / "tmp") as wav:
        result = await engine.transcribe(AudioRef(wav), language=args.language)
        assert args.expect.casefold() in result.text.casefold(), "识别结果不含预期文本"
        assert result.segments, "有声测试素材应产生段落"
    assert not wav.exists(), "成功后须删除识别中间 WAV"
    print(
        json.dumps(
            {
                "device": settings.asr_device,
                "model": args.model,
                "elapsed_seconds": round(time.monotonic() - started, 3),
                **result.model_dump(),
                "text": result.text,
                "scratch_removed": True,
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    asyncio.run(main())
