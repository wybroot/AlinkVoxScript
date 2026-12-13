from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from app.api.auth import CurrentUser, Service
from app.models import TranscriptVersion
from app.services.versions import Batch, SpeakerPatch, access, change_version, version

router = APIRouter(prefix="/api/transcripts/{transcript_id}", tags=["versions"])
BaseVersion = Annotated[int | None, Query(gt=0)]


class VersionInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    version_no: int
    created_by: UUID | None
    created_at: datetime
    locked: bool


class VersionDetail(VersionInfo):
    snapshot: dict[str, Any]


@router.get("/versions")
async def versions(
    transcript_id: UUID, user: CurrentUser, service: Service
) -> list[VersionInfo]:
    await access(service.db, transcript_id, user.id)
    v = TranscriptVersion
    rows = await service.db.execute(
        select(v.version_no, v.created_by, v.created_at, v.locked)
        .where(v.transcript_id == transcript_id)
        .order_by(v.version_no.desc())
    )
    return [VersionInfo.model_validate(row) for row in rows]


@router.get("/versions/{no}")
async def preview(
    transcript_id: UUID, no: int, user: CurrentUser, service: Service
) -> VersionDetail:
    await access(service.db, transcript_id, user.id)
    return VersionDetail.model_validate(await version(service.db, transcript_id, no))


@router.put("/segments")
async def update(
    transcript_id: UUID, body: Batch, user: CurrentUser, service: Service
) -> dict[str, int]:
    return {
        "version_no": await change_version(
            service, transcript_id, user.id, "update", batch=body
        )
    }


@router.patch("/speakers/{speaker_id}")
async def edit_speaker(
    transcript_id: UUID,
    speaker_id: UUID,
    body: SpeakerPatch,
    user: CurrentUser,
    service: Service,
    base_version: BaseVersion = None,
) -> dict[str, int]:
    return {
        "version_no": await change_version(
            service,
            transcript_id,
            user.id,
            "speaker",
            speaker=(speaker_id, body),
            base_version=base_version,
        )
    }


@router.post("/versions")
async def snapshot(
    transcript_id: UUID,
    user: CurrentUser,
    service: Service,
    base_version: BaseVersion = None,
) -> dict[str, int]:
    return {
        "version_no": await change_version(
            service, transcript_id, user.id, "snapshot", base_version=base_version
        )
    }


@router.post("/versions/{no}/lock")
async def lock(
    transcript_id: UUID, no: int, user: CurrentUser, service: Service
) -> dict[str, int]:
    return {
        "version_no": await change_version(
            service, transcript_id, user.id, "lock", no=no
        )
    }


@router.post("/versions/{no}/unlock")
async def unlock(
    transcript_id: UUID, no: int, user: CurrentUser, service: Service
) -> dict[str, int]:
    return {
        "version_no": await change_version(
            service, transcript_id, user.id, "unlock", no=no
        )
    }


@router.post("/versions/{no}/restore")
async def restore(
    transcript_id: UUID,
    no: int,
    user: CurrentUser,
    service: Service,
    base_version: BaseVersion = None,
) -> dict[str, int]:
    return {
        "version_no": await change_version(
            service, transcript_id, user.id, "restore", no=no, base_version=base_version
        )
    }
