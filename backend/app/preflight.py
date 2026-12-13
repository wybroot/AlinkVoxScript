"""Explicit deployment checks; never load models in a periodic health probe."""

import asyncio
import sys

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.db import create_engine
from app.services.asr.faster_whisper import FasterWhisperEngine
from app.services.asr.registry import build_engine
from app.services.asr.remote_engine import RemoteEngine
from app.services.engines import default_snapshot
from app.services.storage.blob import S3BlobStore


async def check(settings: Settings) -> None:
    if settings.storage_backend == "s3":
        store = S3BlobStore(settings)
        if not await asyncio.to_thread(store.client.bucket_exists, store.bucket):
            raise RuntimeError("bucket unavailable")
        print("对象存储：桶可访问")
    engine = create_engine(settings)
    try:
        async with AsyncSession(engine) as db:
            config = await default_snapshot(db, settings)
    finally:
        await engine.dispose()
    adapter = build_engine(config.provider, config.config, settings)
    if isinstance(adapter, RemoteEngine):
        await adapter.ensure_loaded()
    elif isinstance(adapter, FasterWhisperEngine):
        await asyncio.to_thread(adapter.ensure_loaded)
    else:
        raise RuntimeError("unsupported default file engine")
    print(f"默认文件识别引擎：{adapter.name}，模型 {adapter.config.model} 已加载")


def main() -> int:
    try:
        asyncio.run(check(get_settings()))
        return 0
    except Exception as exc:
        print(
            f"预检失败（{type(exc).__name__}）。检查存储、默认引擎、密钥和模型目录。",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
