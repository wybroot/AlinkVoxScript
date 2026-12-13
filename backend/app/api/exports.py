from datetime import UTC, datetime
from uuid import UUID

import jwt
from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import or_, select

from app.api.auth import CurrentUser, Service
from app.api.uploads import Storage
from app.core.errors import AppError, ErrorCode
from app.models import File, FileReference, Job, User
from app.services.audit import record
from app.services.dispatch import try_publish
from app.services.export.render import Export
from app.services.jobs import Jobs
from app.services.transcript_access import permitted

router = APIRouter(prefix="/api", tags=["exports"])


@router.post("/transcripts/{tid}/export", status_code=202)
async def create(
    tid: UUID, body: Export, user: CurrentUser, service: Service, request: Request
) -> dict[str, UUID]:
    transcript, _ = await permitted(service.db, tid, user.id)
    if transcript.status != "done":
        raise AppError(ErrorCode.TRANSCRIPT_PROCESSING, "仅已完成的转写可导出")
    job = await Jobs(service.db).create("export", tid)
    job.requested_by = user.id
    job.export_config = body.model_dump()
    entry = record(
        service.db,
        "transcript.export",
        actor=user.id,
        target_type="transcript",
        target=tid,
        ip=service.ip,
        agent=service.agent,
    )
    entry.detail = {"format": body.format, "job_id": str(job.id)}
    await service.db.commit()
    await try_publish(job.id, request.app.state.publish_export)
    return {"job_id": job.id}


def download_url(job: Job, secret: str) -> str:
    assert job.finished_at
    # Stable during the hour following completion and each renewal period.
    start = int(job.finished_at.timestamp())
    period = max(0, int(datetime.now(UTC).timestamp()) - start) // 3600
    token = jwt.encode(
        {"sub": str(job.id), "aud": "export", "exp": start + (period + 1) * 3600},
        secret,
        algorithm="HS256",
    )
    return "/api/exports/" + token


@router.get("/exports/{token}")
async def redeem(token: str, service: Service, storage: Storage) -> RedirectResponse:
    try:
        payload = jwt.decode(
            token,
            service.settings.secret_key.get_secret_value(),
            algorithms=["HS256"],
            audience="export",
            options={"require": ["exp", "sub", "aud"]},
        )
        jid = UUID(payload["sub"])
    except (jwt.InvalidTokenError, ValueError):
        raise AppError(ErrorCode.AUTH_TOKEN_INVALID, "下载链接无效或已过期") from None
    db = service.db
    job = await db.get(Job, jid)
    if not job or job.type != "export" or not job.requested_by or job.status != "done":
        raise AppError(ErrorCode.NOT_FOUND, "导出任务不存在")
    requester = await db.get(User, job.requested_by)
    if not requester or requester.status != "active":
        raise AppError(ErrorCode.FORBIDDEN, "无权下载")
    await permitted(db, job.ref_id, job.requested_by)
    now = datetime.now(UTC)
    file = await db.scalar(
        select(File)
        .join(FileReference)
        .where(
            File.id == job.output_id,
            File.kind == "export",
            File.status == "ready",
            FileReference.transcript_id == job.ref_id,
            FileReference.released_at.is_(None),
            or_(FileReference.expires_at.is_(None), FileReference.expires_at > now),
        )
    )
    if not file:
        raise AppError(ErrorCode.FILE_EXPIRED, "导出文件已过期")
    ttl = min(3600, payload["exp"] - int(now.timestamp()))
    if file.expires_at:
        ttl = min(ttl, int((file.expires_at - now).total_seconds()))
    if ttl <= 0:
        raise AppError(ErrorCode.FILE_EXPIRED, "导出文件已过期")
    url = await storage.stores[file.storage].presign_get(file.object_key, ttl=ttl)
    return RedirectResponse(
        url,
        status_code=302,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )
