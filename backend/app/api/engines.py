import asyncio
from datetime import UTC, datetime
from time import monotonic
from typing import Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, update

from app.api.auth import Service
from app.api.configuration import Admin, save
from app.core.errors import AppError, ErrorCode
from app.models import EngineConfig
from app.services import llm
from app.services.asr.faster_whisper import FasterWhisperEngine
from app.services.asr.funasr import FunASREngine
from app.services.asr.registry import build_engine
from app.services.asr.remote_engine import RemoteEngine
from app.services.engines import decrypt, encrypt

router = APIRouter(prefix="/api/admin/engines", tags=["engines"])


class Create(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=64, pattern=r"^[^\x00]+$")
    kind: Literal["asr", "llm"]
    provider: Literal[
        "faster_whisper", "funasr", "mock_asr", "openai_compat", "ollama", "mock_llm"
    ]
    config: dict[str, Any]
    enabled: bool = True
    is_default: bool = False


class Patch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(default="", min_length=1, max_length=64, pattern=r"^[^\x00]+$")
    config: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    is_default: bool = False


class Info(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    kind: str
    provider: str
    name: str
    config_preview: dict[str, Any]
    enabled: bool
    is_default: bool


async def lock(service: Service) -> None:
    await service.db.execute(select(func.pg_advisory_xact_lock(714205)))


async def get(service: Service, eid: UUID) -> EngineConfig:
    row = await service.db.get(EngineConfig, eid)
    if not row:
        raise AppError(ErrorCode.NOT_FOUND, "引擎不存在")
    return row


def configure(service: Service, row: EngineConfig, config: dict[str, Any]) -> None:
    if row.kind == "asr":
        build_engine(row.provider, config, service.settings)
    else:
        llm.build_engine(row.provider, config)
    row.config_encrypted = encrypt(service.settings, config)
    row.config_preview = {
        key: config[key]
        for key in ("model", "base_url", "cpu_threads", "compute_type")
        if key in config
    }
    if "api_key" in config:
        row.config_preview["api_key"] = "******"


async def activate(service: Service, row: EngineConfig) -> None:
    if row.provider == "funasr":
        raise AppError(ErrorCode.CONFIG_CONFLICT, "实时专用引擎不能设为文件转写默认值")
    if not row.enabled:
        raise AppError(ErrorCode.CONFIG_CONFLICT, "已禁用引擎不能设为默认")
    await service.db.execute(
        update(EngineConfig)
        .where(
            EngineConfig.kind == row.kind,
            EngineConfig.is_default,
            EngineConfig.id != row.id,
        )
        .values(is_default=False, updated_at=datetime.now(UTC))
    )
    row.is_default = True


@router.get("")
async def listing(user: Admin, service: Service) -> list[Info]:
    rows = await service.db.scalars(
        select(EngineConfig).order_by(EngineConfig.kind, EngineConfig.created_at)
    )
    return [Info.model_validate(r) for r in rows]


@router.post("", status_code=201)
async def create(body: Create, user: Admin, service: Service) -> Info:
    await lock(service)
    row = EngineConfig(
        id=uuid4(),
        name=body.name,
        kind=body.kind,
        provider=body.provider,
        enabled=body.enabled,
        is_default=False,
    )
    configure(service, row, body.config)
    if body.is_default:
        await activate(service, row)
    service.db.add(row)
    await save(service, user, "engine", "create", row.id)
    return Info.model_validate(row)


@router.patch("/{eid}")
async def change(eid: UUID, body: Patch, user: Admin, service: Service) -> Info:
    await lock(service)
    row = await get(service, eid)
    if row.is_default and (
        not body.enabled
        or ("is_default" in body.model_fields_set and not body.is_default)
    ):
        raise AppError(ErrorCode.CONFIG_CONFLICT, "请先设置其他默认引擎")
    if body.name:
        row.name = body.name
    if "enabled" in body.model_fields_set:
        row.enabled = body.enabled
    if body.config:
        config = decrypt(service.settings, row.config_encrypted)
        if (
            "api_key" in config
            and "api_key" not in body.config
            and body.config.get("base_url", config.get("base_url"))
            != config.get("base_url")
        ):
            raise AppError(ErrorCode.VALIDATION_ERROR, "修改服务地址时必须重填密钥")
        configure(service, row, {**config, **body.config})
    if body.is_default:
        await activate(service, row)
    row.updated_at = datetime.now(UTC)
    await save(service, user, "engine", "update", eid)
    return Info.model_validate(row)


@router.delete("/{eid}", status_code=204)
async def remove(eid: UUID, user: Admin, service: Service) -> None:
    await lock(service)
    row = await get(service, eid)
    if row.is_default:
        raise AppError(ErrorCode.CONFIG_CONFLICT, "不能删除默认引擎")
    await service.db.delete(row)
    await save(service, user, "engine", "delete", eid)


@router.post("/{eid}/test")
async def test(eid: UUID, user: Admin, service: Service) -> dict[str, object]:
    row = await get(service, eid)
    start = monotonic()
    ok = True
    try:
        config = decrypt(service.settings, row.config_encrypted)
        if row.kind == "llm":
            async with asyncio.timeout(15):
                await llm.build_engine(row.provider, config).generate("请回复 OK")
        else:
            engine = build_engine(row.provider, config, service.settings)
            if isinstance(engine, FasterWhisperEngine):
                await asyncio.to_thread(engine.ensure_loaded)
            elif isinstance(engine, RemoteEngine):
                await engine.ensure_loaded()
            elif isinstance(engine, FunASREngine):
                await engine.recognize(bytes(32000))
    except Exception:
        ok = False
    latency = round((monotonic() - start) * 1000)
    await save(service, user, "engine", "test", eid)
    return {
        "ok": ok,
        "latency_ms": latency,
        **({} if ok else {"error": "ENGINE_TEST_FAILED"}),
    }
