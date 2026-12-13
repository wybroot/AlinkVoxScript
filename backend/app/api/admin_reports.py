from datetime import UTC, date, datetime, time
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import ColumnElement, func, null, select

from app.api.auth import Service
from app.api.configuration import Admin
from app.api.uploads import Storage
from app.core.errors import AppError, ErrorCode
from app.models import AuditLog, EngineConfig, UsageRecord, User

router = APIRouter(prefix="/api/admin", tags=["admin-reports"])


def period(
    start: Annotated[date | None, Query(alias="from")] = None, to: date | None = None
) -> tuple[datetime, datetime]:
    if start and to and start > to:
        raise AppError(ErrorCode.VALIDATION_ERROR, "开始日期不能晚于结束日期")
    return (
        datetime.combine(start or date.min, time.min, UTC),
        datetime.combine(to or date.max, time.max, UTC),
    )


Period = Annotated[tuple[datetime, datetime], Depends(period)]


@router.get("/stats/usage")
async def usage(
    admin: Admin,
    service: Service,
    dates: Period,
    group_by: Literal["user", "engine", "day"] = "day",
) -> dict[str, Any]:
    u = UsageRecord
    key, label = {
        "user": (u.user_id, User.username),
        "engine": (u.engine_id, EngineConfig.name),
        "day": (func.date(func.timezone("UTC", u.created_at)), None),
    }[group_by]
    stmt = (
        select(
            key,
            label if label is not None else null(),
            func.count(),
            func.count().filter(u.kind == "live"),
            func.sum(u.audio_ms),
            func.sum(u.char_count),
        )
        .select_from(u)
        .where(u.created_at.between(*dates))
    )
    if group_by == "engine":
        stmt = stmt.outerjoin(EngineConfig, EngineConfig.id == u.engine_id)
    if group_by == "user":
        stmt = stmt.join(User, User.id == u.user_id)
    rows = await service.db.execute(
        stmt.group_by(key, *([label] if label is not None else [])).order_by(key.desc())
    )
    return {
        "group_by": group_by,
        "items": [
            dict(
                key=k,
                name=name or str(k or "未指定"),
                count=count,
                live_count=live,
                audio_ms=ms,
                char_count=chars,
            )
            for k, name, count, live, ms, chars in rows
        ],
    }


@router.get("/audit-logs")
async def audit_logs(
    admin: Admin,
    service: Service,
    dates: Period,
    actor_id: UUID | None = None,
    username: Annotated[str, Query(max_length=64)] = "",
    action: Annotated[str, Query(max_length=64)] = "",
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, Any]:
    filters: list[ColumnElement[bool]] = [AuditLog.created_at.between(*dates)]
    if actor_id:
        filters.append(AuditLog.actor_id == actor_id)
    if username:
        filters.append(
            AuditLog.actor_id.in_(select(User.id).where(User.username == username))
        )
    if action:
        filters.append(AuditLog.action == action)
    total = await service.db.scalar(
        select(func.count()).select_from(AuditLog).where(*filters)
    )
    rows = await service.db.execute(
        select(AuditLog, User.username)
        .outerjoin(User, User.id == AuditLog.actor_id)
        .where(*filters)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    )
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": [
            dict(
                id=row.id,
                actor_id=row.actor_id,
                username=username,
                action=row.action,
                target_type=row.target_type,
                target_id=row.target_id,
                ip=str(row.ip) if row.ip else None,
                created_at=row.created_at,
                detail=row.detail,
            )
            for row, username in rows
        ],
    }


@router.get("/storage/stats")
async def storage_stats(admin: Admin, storage: Storage) -> dict[str, Any]:
    return await storage.stats()
