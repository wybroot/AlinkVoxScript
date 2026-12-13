from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import delete, select

from app.api.auth import CurrentUser, Service
from app.core.errors import AppError, ErrorCode
from app.models import Tag, TranscriptTag
from app.services.transcript_access import permitted

router = APIRouter(prefix="/api", tags=["tags"])
Name = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=32, pattern=r"^[^\x00]+$"
    ),
]
Color = Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}$")]


class TagPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name | None = None
    color: Color | None = None


class TagCreate(TagPatch):
    name: Name
    color: Color = "#64748b"


class TagInfo(TagCreate):
    id: UUID


class TagSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tag_ids: list[UUID] = Field(max_length=1000)


@router.get("/tags")
async def listing(user: CurrentUser, service: Service) -> list[TagInfo]:
    rows = await service.db.scalars(
        select(Tag).where(Tag.owner_id == user.id).order_by(Tag.name, Tag.id)
    )
    return [TagInfo.model_validate(row, from_attributes=True) for row in rows]


async def owned(service: Service, uid: UUID, tag_id: UUID) -> Tag:
    tag = await service.db.get(Tag, tag_id)
    if not tag or tag.owner_id != uid:
        raise AppError(ErrorCode.NOT_FOUND, "标签不存在")
    return tag


async def save(service: Service, tag: Tag) -> TagInfo:
    if await service.db.scalar(
        select(Tag.id).where(
            Tag.owner_id == tag.owner_id, Tag.name == tag.name, Tag.id != tag.id
        )
    ):
        raise AppError(ErrorCode.TAG_DUPLICATE, "标签名重复")
    service.db.add(tag)
    await service.db.commit()
    return TagInfo.model_validate(tag, from_attributes=True)


@router.post("/tags", status_code=201)
async def create(body: TagCreate, user: CurrentUser, service: Service) -> TagInfo:
    return await save(service, Tag(owner_id=user.id, **body.model_dump()))


@router.patch("/tags/{tag_id}")
async def update(
    tag_id: UUID, body: TagPatch, user: CurrentUser, service: Service
) -> TagInfo:
    tag = await owned(service, user.id, tag_id)
    fields = body.model_dump(exclude_unset=True)
    if not fields or None in fields.values():
        raise AppError(ErrorCode.VALIDATION_ERROR, "请填写标签信息")
    with service.db.no_autoflush:
        for key, value in fields.items():
            setattr(tag, key, value)
        tag.updated_at = datetime.now(UTC)
        return await save(service, tag)


@router.delete("/tags/{tag_id}", status_code=204)
async def remove(tag_id: UUID, user: CurrentUser, service: Service) -> Response:
    await service.db.delete(await owned(service, user.id, tag_id))
    await service.db.commit()
    return Response(status_code=204)


@router.put("/transcripts/{tid}/tags")
async def assign(
    tid: UUID, body: TagSelection, user: CurrentUser, service: Service
) -> TagSelection:
    db = service.db
    await permitted(db, tid, user.id, write=True)
    tags = select(Tag.id).where(Tag.owner_id == user.id)
    requested = set(body.tag_ids)
    if (
        requested
        and set(await db.scalars(tags.where(Tag.id.in_(requested)))) != requested
    ):
        raise AppError(ErrorCode.NOT_FOUND, "标签不存在")
    await db.execute(
        delete(TranscriptTag).where(
            TranscriptTag.transcript_id == tid, TranscriptTag.tag_id.in_(tags)
        )
    )
    db.add_all(TranscriptTag(transcript_id=tid, tag_id=key) for key in requested)
    await db.commit()
    return TagSelection(tag_ids=sorted(requested))
