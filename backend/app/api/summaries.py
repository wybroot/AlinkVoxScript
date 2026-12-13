from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import Select, delete, select
from sqlalchemy.dialects.postgresql import insert

from app.api.auth import CurrentUser, Service
from app.core.errors import AppError, ErrorCode
from app.models import Job, Summary, SystemSetting
from app.services.audit import record
from app.services.dispatch import try_publish
from app.services.summary import MEETING, enqueue
from app.services.transcript_access import permitted

router = APIRouter(prefix="/api", tags=["summaries"])

Trigger = Literal["auto", "manual"]


class Preference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    trigger: Trigger | None


class PreferenceInfo(Preference):
    default: Trigger


@router.get("/me/summary-preference")
async def preference(user: CurrentUser, service: Service) -> PreferenceInfo:
    default = await service.db.get(SystemSetting, "summary_trigger")
    override = await service.db.get(
        SystemSetting, "user_summary_override:" + str(user.id)
    )
    return PreferenceInfo(
        default=default.value if default else "manual",
        trigger=override.value if override else None,
    )


@router.put("/me/summary-preference")
async def set_preference(
    body: Preference, user: CurrentUser, service: Service
) -> PreferenceInfo:
    key = "user_summary_override:" + str(user.id)
    if body.trigger is None:
        await service.db.execute(delete(SystemSetting).where(SystemSetting.key == key))
    else:
        fields = dict(
            value=body.trigger, updated_by=user.id, updated_at=datetime.now(UTC)
        )
        await service.db.execute(
            insert(SystemSetting)
            .values(key=key, **fields)
            .on_conflict_do_update(index_elements=["key"], set_=fields)
        )
    record(
        service.db,
        "summary.preference",
        actor=user.id,
        target_type="user",
        target=user.id,
        ip=service.ip,
        agent=service.agent,
    )
    result = await preference(user, service)
    await service.db.commit()
    return result


class Generate(BaseModel):
    template_id: UUID = MEETING


class Info(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    template_id: UUID | None
    source_version: int | None
    status: str
    model: str | None
    content_md: str | None
    output_mode: str
    structured: dict[str, Any] | None
    tokens_in: int | None
    tokens_out: int | None
    created_at: datetime


@router.post("/transcripts/{tid}/summaries", status_code=202)
async def generate(
    tid: UUID, body: Generate, user: CurrentUser, service: Service, request: Request
) -> dict[str, UUID]:
    t, _ = await permitted(service.db, tid, user.id, write=True)
    if t.status != "done":
        raise AppError(ErrorCode.TRANSCRIPT_PROCESSING, "转写未完成")
    # A lost 202 response must not enqueue another paid request on retry.
    pending = await service.db.scalar(
        select(Job.id)
        .join(Summary, Summary.id == Job.ref_id)
        .where(
            Job.type == "summarize",
            Job.requested_by == user.id,
            Job.status.in_(["queued", "running"]),
            Summary.transcript_id == tid,
            Summary.template_id == body.template_id,
        )
        .order_by(Summary.created_at.desc())
        .limit(1)
    )
    if pending:
        return {"job_id": pending}
    job = await enqueue(service.db, service.settings, tid, user.id, body.template_id)
    await service.db.commit()
    await try_publish(job.id, request.app.state.publish_summary)
    return {"job_id": job.id}


def history(tid: UUID) -> Select[tuple[Summary]]:
    return (
        select(Summary)
        .where(Summary.transcript_id == tid)
        .order_by(Summary.created_at.desc(), Summary.id)
    )


@router.get("/transcripts/{tid}/summaries")
async def summaries(tid: UUID, user: CurrentUser, service: Service) -> list[Info]:
    await permitted(service.db, tid, user.id)
    return [Info.model_validate(row) for row in await service.db.scalars(history(tid))]


@router.get("/summaries/{sid}")
async def read(sid: UUID, user: CurrentUser, service: Service) -> Info:
    row = await service.db.get(Summary, sid)
    if not row:
        raise AppError(ErrorCode.NOT_FOUND, "摘要不存在")
    await permitted(service.db, row.transcript_id, user.id)
    return Info.model_validate(row)
