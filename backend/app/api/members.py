"""Owner-only collaboration, with exact account lookup for the share panel."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from app.api.auth import CurrentUser, Service
from app.core.errors import AppError, ErrorCode
from app.models import TranscriptMember, User
from app.services.audit import record
from app.services.transcript_access import permitted

router = APIRouter(prefix="/api/transcripts/{transcript_id}/members", tags=["members"])


class Grant(BaseModel):
    model_config = ConfigDict(extra="forbid")
    permission: Literal["view", "edit"]


class Invitation(Grant):
    user_id: UUID


class Member(Grant):
    user_id: UUID
    username: str
    display_name: str


async def owner(
    service: Service, tid: UUID, actor: UUID, *, write: bool = False
) -> None:
    t, permission = await permitted(service.db, tid, actor, write=write)
    if permission != "owner":
        raise AppError(ErrorCode.FORBIDDEN, "仅所有者可以管理成员")
    if t.status != "done":
        raise AppError(ErrorCode.TRANSCRIPT_PROCESSING, "转写完成后可以分享")


@router.get("")
async def listing(
    transcript_id: UUID, user: CurrentUser, service: Service
) -> list[Member]:
    await owner(service, transcript_id, user.id)
    m = TranscriptMember
    rows = await service.db.execute(
        select(m.user_id, m.permission, User.username, User.display_name)
        .join(User, User.id == m.user_id)
        .where(m.transcript_id == transcript_id)
        .order_by(m.created_at, m.id)
    )
    return [Member.model_validate(row, from_attributes=True) for row in rows]


@router.get("/lookup")
async def lookup(
    transcript_id: UUID, username: str, user: CurrentUser, service: Service
) -> dict[str, UUID]:
    await owner(service, transcript_id, user.id)
    uid = await service.db.scalar(
        select(User.id).where(User.username == username, User.status == "active")
    )
    if not uid:
        raise AppError(ErrorCode.NOT_FOUND, "未找到可添加的用户")
    return {"user_id": uid}


async def modify(
    service: Service,
    tid: UUID,
    actor: UUID,
    uid: UUID,
    grant: Grant | None,
    *,
    adding: bool = False,
) -> None:
    await owner(service, tid, actor, write=True)
    db = service.db
    member = await db.scalar(
        select(TranscriptMember).where(
            TranscriptMember.transcript_id == tid, TranscriptMember.user_id == uid
        )
    )
    if adding and grant:
        if uid == actor or member:
            raise AppError(ErrorCode.VALIDATION_ERROR, "不能添加自己或已有成员")
        if not await db.scalar(
            select(User.id).where(User.id == uid, User.status == "active")
        ):
            raise AppError(ErrorCode.NOT_FOUND, "未找到可添加的用户")
        db.add(
            TranscriptMember(
                transcript_id=tid,
                user_id=uid,
                permission=grant.permission,
                added_by=actor,
            )
        )
        action = "add"
    elif not member:
        raise AppError(ErrorCode.NOT_FOUND, "成员不存在")
    elif grant:
        member.permission = grant.permission
        action = "change"
    else:
        await db.delete(member)
        action = "remove"
    entry = record(
        db,
        "transcript.share",
        actor=actor,
        target_type="transcript",
        target=tid,
        ip=service.ip,
        agent=service.agent,
    )
    entry.detail = {
        "action": action,
        "user_id": str(uid),
        "permission": grant.permission if grant else None,
    }
    await db.commit()


@router.post("", status_code=201)
async def invite(
    transcript_id: UUID, body: Invitation, user: CurrentUser, service: Service
) -> Invitation:
    await modify(service, transcript_id, user.id, body.user_id, body, adding=True)
    return body


@router.patch("/{user_id}")
async def update(
    transcript_id: UUID, user_id: UUID, body: Grant, user: CurrentUser, service: Service
) -> Grant:
    await modify(service, transcript_id, user.id, user_id, body)
    return body


@router.delete("/{user_id}", status_code=204)
async def remove(
    transcript_id: UUID, user_id: UUID, user: CurrentUser, service: Service
) -> Response:
    await modify(service, transcript_id, user.id, user_id, None)
    return Response(status_code=204)
