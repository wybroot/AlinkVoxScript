"""Resource access is owner -> explicit member -> hidden, including admins."""

from typing import Literal, cast
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, ErrorCode
from app.models import Transcript, TranscriptMember

Permission = Literal["owner", "edit", "view"]


async def permitted(
    db: AsyncSession, transcript_id: UUID, user_id: UUID, *, write: bool = False
) -> tuple[Transcript, Permission]:
    record = await db.get(
        Transcript, transcript_id, with_for_update=True if write else None
    )
    if record is None or record.deleted_at is not None:
        raise AppError(ErrorCode.NOT_FOUND, "转写不存在")
    if record.owner_id == user_id:
        return record, "owner"
    member = await db.scalar(
        select(TranscriptMember.permission).where(
            TranscriptMember.transcript_id == transcript_id,
            TranscriptMember.user_id == user_id,
        )
    )
    if member not in {"view", "edit"}:
        raise AppError(ErrorCode.NOT_FOUND, "转写不存在")
    return record, cast(Permission, member)
