"""Encrypted ASR bootstrap and immutable per-job configuration snapshots."""

import argparse
import asyncio
import json
import sys
from typing import Any
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken
from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.db import create_engine
from app.core.errors import AppError
from app.models import EngineConfig
from app.services.asr.base import unavailable
from app.services.asr.registry import build_engine


class EngineSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    engine_id: UUID
    provider: str
    config: dict[str, Any]
    hotwords: tuple[str, ...] = ()


def cipher(settings: Settings) -> Fernet:
    try:
        return Fernet(settings.fernet_key.get_secret_value().encode("ascii"))
    except (ValueError, UnicodeError):
        raise unavailable() from None


def encrypt(settings: Settings, value: dict[str, Any]) -> str:
    return (
        cipher(settings)
        .encrypt(json.dumps(value, ensure_ascii=False).encode())
        .decode()
    )


def decrypt(settings: Settings, value: str) -> dict[str, Any]:
    try:
        decoded = json.loads(cipher(settings).decrypt(value.encode()))
        if not isinstance(decoded, dict):
            raise ValueError("Invalid configuration")
        return decoded
    except (InvalidToken, ValueError, UnicodeError):
        raise unavailable() from None


def snapshot(settings: Settings, value: str | None) -> EngineSnapshot:
    try:
        return EngineSnapshot.model_validate(decrypt(settings, value or ""))
    except ValidationError:
        raise unavailable() from None


async def default_snapshot(db: AsyncSession, settings: Settings) -> EngineSnapshot:
    return await selected_snapshot(db, settings)


async def selected_snapshot(
    db: AsyncSession, settings: Settings, engine_id: UUID | None = None
) -> EngineSnapshot:
    query = select(EngineConfig).where(EngineConfig.kind == "asr", EngineConfig.enabled)
    query = query.where(
        EngineConfig.is_default if engine_id is None else EngineConfig.id == engine_id
    )
    config = await db.scalar(query.with_for_update(read=True))
    if config is None:
        raise unavailable()
    plain = decrypt(settings, config.config_encrypted)
    build_engine(config.provider, plain, settings)
    return EngineSnapshot(engine_id=config.id, provider=config.provider, config=plain)


async def seed_default(
    db: AsyncSession, settings: Settings, provider: str, config: dict[str, Any]
) -> EngineConfig:
    build_engine(provider, config, settings)
    await db.execute(select(func.pg_advisory_xact_lock(714205)))
    existing = await db.scalar(
        select(EngineConfig).where(EngineConfig.kind == "asr", EngineConfig.is_default)
    )
    if existing is not None:
        return existing
    record = EngineConfig(
        kind="asr",
        provider=provider,
        name="默认语音识别",
        config_encrypted=encrypt(settings, config),
        config_preview={"model": config.get("model")}
        if provider == "faster_whisper"
        else {},
        is_default=True,
    )
    db.add(record)
    await db.flush()
    return record


def main() -> int:
    parser = argparse.ArgumentParser(
        description="幂等初始化默认 ASR 引擎（不覆盖已有默认引擎）"
    )
    parser.add_argument(
        "--provider", choices=["faster_whisper", "mock_asr"], default="faster_whisper"
    )
    parser.add_argument("--model", default="large-v3")
    args = parser.parse_args()

    async def run() -> UUID:
        settings = get_settings()
        engine = create_engine(settings)
        try:
            async with AsyncSession(engine) as db, db.begin():
                record = await seed_default(
                    db,
                    settings,
                    args.provider,
                    {"model": args.model} if args.provider == "faster_whisper" else {},
                )
                return record.id
        finally:
            await engine.dispose()

    try:
        print(json.dumps({"engine_id": str(asyncio.run(run()))}))
        return 0
    except (AppError, ValueError, OSError, SQLAlchemyError):
        print("引擎初始化失败；请检查迁移、FERNET_KEY 和配置。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
