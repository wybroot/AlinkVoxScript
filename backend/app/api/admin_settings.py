from contextlib import aclosing
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import Service
from app.api.configuration import Admin
from app.core.errors import AppError, ErrorCode
from app.models import File, FileReference, SystemSetting, Transcript
from app.services.audit import record
from app.services.engines import decrypt, encrypt
from app.services.live.network import SETTING, Source, frames, issue

router = APIRouter(prefix="/api/admin/settings", tags=["admin-settings"])
RETENTION = {
    "original_retention_days": ["upload_original"],
    "playback_retention_days": ["playback_audio", "live_recording"],
    "export_retention_days": ["export"],
}


class Policies(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    summary_trigger: Literal["manual", "auto"] = "manual"
    file_max_hours: float | None = Field(default=None, gt=0, le=100000)
    storage_quota_gb: float = Field(default=10, gt=0, le=10**9)
    original_retention_days: int = Field(default=30, ge=0, le=36500)
    playback_retention_days: int = Field(default=90, ge=0, le=36500)
    export_retention_days: int = Field(default=7, ge=0, le=36500)
    max_upload_mb: int = Field(default=2048, gt=0, le=10**9)
    upload_mode: Literal["direct", "proxy"] = "direct"
    live_default_save_audio: bool = True
    streaming_strategy: Literal["fixed_window", "local_agreement"] = "fixed_window"
    capture_grace_seconds: int = Field(default=30, ge=1, le=300)
    login_rate_limit: str = Field(
        default="5/5min", pattern=r"^[1-9][0-9]{0,2}/[1-9][0-9]{0,2}min$"
    )


async def reschedule(db: AsyncSession, key: str, days: int) -> None:
    kinds = RETENTION[key]
    active = FileReference.released_at.is_(None)
    reschedulable = (
        active
        & ~select(Transcript.id)
        .where(
            Transcript.id == FileReference.transcript_id,
            Transcript.deleted_at.is_not(None),
        )
        .exists()
    )
    files = (
        select(File.id)
        .where(File.kind.in_(kinds), File.status == "ready")
        .with_for_update()
    )
    deadline = FileReference.created_at + timedelta(days=days)
    if days == 0 and "upload_original" in kinds:
        from sqlalchemy import case

        deadline = case(
            (
                FileReference.transcript_id.is_(None),
                FileReference.created_at + timedelta(minutes=15),
            ),
            else_=deadline,
        )
    await db.execute(
        update(FileReference)
        .where(
            reschedulable,
            FileReference.file_id.in_(files),
            FileReference.expires_at.is_not(None),
        )
        .values(expires_at=deadline)
        .execution_options(synchronize_session=False)
    )
    earliest = (
        select(func.min(FileReference.expires_at))
        .where(active, FileReference.file_id == File.id)
        .scalar_subquery()
    )
    await db.execute(
        update(File)
        .where(File.kind.in_(kinds), File.status == "ready")
        .values(expires_at=earliest, updated_at=func.now())
    )
    if key == "playback_retention_days":
        audio = (
            select(
                FileReference.transcript_id.label("tid"),
                func.max(FileReference.expires_at).label("expiry"),
            )
            .join(File)
            .where(active, File.kind.in_(kinds), File.status == "ready")
            .group_by(FileReference.transcript_id)
            .subquery()
        )
        await db.execute(
            update(Transcript)
            .where(Transcript.id == audio.c.tid)
            .values(audio_expires_at=audio.c.expiry)
            .execution_options(synchronize_session=False)
        )


@router.get("/audio-source")
async def audio_source(admin: Admin, service: Service) -> dict[str, object]:
    row = await service.db.get(SystemSetting, SETTING)
    if not row:
        return {"configured": False}
    source = Source.model_validate(decrypt(service.settings, row.value))
    return {
        "configured": True,
        "protocol": source.url.split(":")[0].lower(),
        "channel": source.channel,
    }


@router.post("/audio-source/test")
async def test_source(admin: Admin, service: Service) -> dict[str, object]:
    row = await service.db.get(SystemSetting, SETTING)
    if not row:
        raise AppError(ErrorCode.CONFIG_CONFLICT, "未配置网络音频源")
    source = Source.model_validate(decrypt(service.settings, row.value))
    record(
        service.db,
        "admin.audio_source.test",
        actor=admin.id,
        target_type="settings",
        ip=service.ip,
        agent=service.agent,
    )
    await service.db.commit()
    try:
        async with aclosing(frames(source)) as audio:
            chunk = await anext(audio)
            if len(chunk) < 3200:
                return {"ok": False, "issue": "no_audio"}
    except (StopAsyncIteration, OSError) as exc:
        return {"ok": False, "issue": issue(exc, False)}
    return {"ok": True, "silent": not any(chunk)}


@router.put("/audio-source")
async def set_source(body: Source, admin: Admin, service: Service) -> dict[str, bool]:
    fields = dict(
        value=encrypt(service.settings, body.model_dump()),
        updated_by=admin.id,
        updated_at=datetime.now(UTC),
    )
    await service.db.execute(
        insert(SystemSetting)
        .values(key=SETTING, **fields)
        .on_conflict_do_update(index_elements=["key"], set_=fields)
    )
    record(
        service.db,
        "admin.audio_source.update",
        actor=admin.id,
        target_type="settings",
        ip=service.ip,
        agent=service.agent,
    )
    await service.db.commit()
    return {"configured": True}


@router.delete("/audio-source")
async def clear_source(admin: Admin, service: Service) -> dict[str, bool]:
    row = await service.db.get(SystemSetting, SETTING)
    if row:
        await service.db.delete(row)
        record(
            service.db,
            "admin.audio_source.delete",
            actor=admin.id,
            target_type="settings",
            ip=service.ip,
            agent=service.agent,
        )
        await service.db.commit()
    return {"configured": False}


@router.get("")
async def read(admin: Admin, service: Service) -> Policies:
    rows = await service.db.scalars(
        select(SystemSetting).where(SystemSetting.key.in_(Policies.model_fields.keys()))
    )
    return Policies(**{row.key: row.value for row in rows})


@router.patch("")
async def patch(body: Policies, admin: Admin, service: Service) -> Policies:
    changes: dict[str, Any] = body.model_dump(exclude_unset=True)
    if not changes:
        raise AppError(ErrorCode.VALIDATION_ERROR, "请选择要修改的设置")
    db = service.db
    await db.execute(select(func.pg_advisory_xact_lock(0x564F58504F4C)))
    current = await read(admin, service)
    for key, value in changes.items():
        fields = dict(value=value, updated_by=admin.id, updated_at=datetime.now(UTC))
        await db.execute(
            insert(SystemSetting)
            .values(key=key, **fields)
            .on_conflict_do_update(index_elements=["key"], set_=fields)
        )
        if key in RETENTION and value != getattr(current, key):
            await reschedule(db, key, value)
    record(
        db,
        "admin.settings.update",
        actor=admin.id,
        target_type="settings",
        ip=service.ip,
        agent=service.agent,
    ).detail = {"fields": sorted(changes)}
    await db.commit()
    return current.model_copy(update=changes)
