from uuid import UUID

from fastapi import APIRouter, Request

from app.api.auth import CurrentUser, Service
from app.api.exports import download_url
from app.api.uploads import Storage
from app.services.audit import record
from app.services.dispatch import try_publish
from app.services.jobs import Jobs, resource
from app.services.transcripts import retry_transcript

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


@router.post("/{job_id}/retry", status_code=202)
async def retry(
    job_id: UUID,
    user: CurrentUser,
    service: Service,
    storage: Storage,
    request: Request,
) -> dict[str, UUID]:
    job = await retry_transcript(storage, user.id, job_id)
    entry = record(
        service.db,
        "transcript.retry",
        actor=user.id,
        target_type="transcript",
        target=job.ref_id,
        ip=service.ip,
        agent=service.agent,
    )
    entry.detail = {"previous_job_id": str(job_id), "job_id": str(job.id)}
    await service.db.commit()
    await try_publish(job.id, request.app.state.publish_job)
    return {"transcript_id": job.ref_id, "job_id": job.id}


@router.get("/{job_id}")
async def get_job(
    job_id: UUID, user: CurrentUser, service: Service
) -> dict[str, object]:
    job = await Jobs(service.db).owned(user.id, job_id)
    result = resource(job)
    if job.type == "export" and job.status == "done":
        result["download_url"] = download_url(
            job, service.settings.secret_key.get_secret_value()
        )
    return result


@router.post("/{job_id}/cancel")
async def cancel(
    job_id: UUID, user: CurrentUser, service: Service
) -> dict[str, object]:
    job = await Jobs(service.db).cancel(user.id, job_id)
    await service.db.commit()
    return resource(job)
