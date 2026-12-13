from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select

from app.api.auth import CurrentUser, Service
from app.core.errors import AppError, ErrorCode
from app.models import Folder, LiveSession, Transcript
from app.services.audit import record
from app.services.transcript_access import permitted

folders = APIRouter(tags=["folders"])


@folders.get("/api/folders")
async def folder_list(user: CurrentUser, service: Service) -> list[dict[str, object]]:
    rows = (
        await service.db.scalars(
            select(Folder)
            .where(Folder.owner_id == user.id)
            .order_by(Folder.sort_order, Folder.name, Folder.id)
        )
    ).all()
    children: dict[UUID | None, list[dict[str, object]]] = {}
    for row in rows:
        children.setdefault(row.parent_id, []).append(
            {
                "id": row.id,
                "name": row.name,
                "children": children.setdefault(row.id, []),
            }
        )
    return children.get(None, [])


Name = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=64, pattern=r"^[^\x00]+$"
    ),
]


class FolderPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name | None = None
    parent_id: UUID | None = None
    sort_order: int = Field(default=0, ge=0, le=2147483647, strict=True)


class FolderCreate(FolderPatch):
    name: Name


class FolderInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    parent_id: UUID | None
    sort_order: int


async def folder(service: Service, fid: UUID, owner: UUID) -> Folder:
    row = await service.db.scalar(
        select(Folder)
        .where(Folder.id == fid, Folder.owner_id == owner)
        .with_for_update()
    )
    if not row:
        raise AppError(ErrorCode.NOT_FOUND, "文件夹不存在")
    return row


@folders.post("/api/folders", status_code=201)
async def create(body: FolderCreate, user: CurrentUser, service: Service) -> FolderInfo:
    if body.parent_id:
        await folder(service, body.parent_id, user.id)
    row = Folder(owner_id=user.id, **body.model_dump())
    service.db.add(row)
    await service.db.commit()
    return FolderInfo.model_validate(row)


@folders.patch("/api/folders/{fid}")
async def update(
    fid: UUID, body: FolderPatch, user: CurrentUser, service: Service
) -> FolderInfo:
    row = await folder(service, fid, user.id)
    if not body.model_fields_set or ("name" in body.model_fields_set and not body.name):
        raise AppError(ErrorCode.VALIDATION_ERROR, "文件夹名称不能为空")
    if body.parent_id:
        # All mutations of the tree are serialized by the owner's auth row lock.
        parents = dict(
            (
                await service.db.execute(
                    select(Folder.id, Folder.parent_id).where(
                        Folder.owner_id == user.id
                    )
                )
            )
            .tuples()
            .all()
        )
        parent: UUID | None = body.parent_id
        while parent:
            if parent not in parents:
                raise AppError(ErrorCode.NOT_FOUND, "文件夹不存在")
            if parent == fid:
                raise AppError(ErrorCode.VALIDATION_ERROR, "不能移动到自身或子文件夹")
            parent = parents[parent]
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(row, field, value)
    row.updated_at = datetime.now(UTC)
    await service.db.commit()
    return FolderInfo.model_validate(row)


@folders.delete("/api/folders/{fid}", status_code=204)
async def remove(fid: UUID, user: CurrentUser, service: Service) -> Response:
    row = await folder(service, fid, user.id)
    if (
        await service.db.scalar(
            select(Folder.id).where(Folder.parent_id == fid).limit(1)
        )
        or await service.db.scalar(
            select(Transcript.id)
            .where(Transcript.folder_id == fid, Transcript.deleted_at.is_(None))
            .limit(1)
        )
        or await service.db.scalar(
            select(LiveSession.id)
            .where(
                LiveSession.folder_id == fid,
                LiveSession.status.in_(("idle", "live", "ending")),
            )
            .limit(1)
        )
    ):
        raise AppError(ErrorCode.FOLDER_NOT_EMPTY, "文件夹非空")
    await service.db.delete(row)
    await service.db.commit()
    return Response(status_code=204)


class Metadata(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: (
        Annotated[
            str,
            StringConstraints(
                strip_whitespace=True,
                min_length=1,
                max_length=255,
                pattern=r"^[^\x00]+$",
            ),
        ]
        | None
    ) = None
    folder_id: UUID | None = None


@folders.patch("/api/transcripts/{tid}")
async def move(
    tid: UUID, body: Metadata, user: CurrentUser, service: Service
) -> Metadata:
    t, role = await permitted(service.db, tid, user.id, write=True)
    if role == "view":
        raise AppError(ErrorCode.FORBIDDEN, "没有编辑权限")
    if t.status in ("processing", "queued"):
        raise AppError(ErrorCode.TRANSCRIPT_PROCESSING, "请等待转写完成")
    if not body.model_fields_set or (
        "title" in body.model_fields_set and not body.title
    ):
        raise AppError(ErrorCode.VALIDATION_ERROR, "请提供标题或文件夹")
    if body.folder_id:
        await folder(service, body.folder_id, t.owner_id)
    if "folder_id" in body.model_fields_set:
        t.folder_id = body.folder_id
    if body.title:
        t.title = body.title
    t.updated_at = datetime.now(UTC)
    record(
        service.db,
        "transcript.update",
        actor=user.id,
        target_type="transcript",
        target=tid,
        ip=service.ip,
        agent=service.agent,
    )
    await service.db.commit()
    return Metadata(title=t.title, folder_id=t.folder_id)
