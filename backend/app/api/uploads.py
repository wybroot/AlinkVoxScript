from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.auth import CurrentUser, Service
from app.services.media import validate_upload
from app.services.storage.service import StorageService

router = APIRouter(prefix="/api/uploads", tags=["uploads"])


def storage_service(request: Request, service: Service) -> StorageService:
    return StorageService(
        service.db, request.app.state.blob_stores, request.app.state.settings
    )


Storage = Annotated[StorageService, Depends(storage_service)]


class InitUpload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    filename: str = Field(min_length=1, max_length=255)
    size_bytes: int = Field(strict=True, gt=0, le=2**63 - 1)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    content_type: str = Field(
        min_length=1, max_length=128, pattern=r"^[^\x00-\x1f\x7f]+$"
    )


@router.get("/limits")
async def limits(user: CurrentUser, storage: Storage) -> dict[str, int]:
    return await storage.upload_limits(user.id)


@router.delete("/{upload_id}", status_code=204)
async def cancel(
    upload_id: UUID, user: CurrentUser, storage: Storage, service: Service
) -> Response:
    await storage.cancel_upload(user.id, upload_id)
    await service.db.commit()
    return Response(status_code=204)


@router.post("/init")
async def init_upload(
    body: InitUpload, user: CurrentUser, storage: Storage, service: Service
) -> dict[str, object]:
    result = await storage.init_upload(user.id, **body.model_dump())
    await service.db.commit()
    return result


@router.put("/{upload_id}/content", status_code=204)
async def content(
    upload_id: UUID,
    request: Request,
    user: CurrentUser,
    storage: Storage,
    service: Service,
) -> Response:
    await storage.proxy_upload(user.id, upload_id, request.stream())
    await service.db.commit()
    return Response(status_code=204)


@router.post("/{upload_id}/complete")
async def complete(
    upload_id: UUID, user: CurrentUser, storage: Storage, service: Service
) -> dict[str, UUID]:
    async def validate(path: Path) -> None:
        limit = await storage.policy("file_max_hours")
        await validate_upload(
            path, max_hours=float(limit) if limit is not None else None
        )

    file_id = await storage.complete_upload(user.id, upload_id, validate=validate)
    await service.db.commit()
    return {"file_id": file_id}
