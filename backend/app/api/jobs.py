from uuid import UUID

from fastapi import APIRouter

from app.api.auth import CurrentUser, Service
from app.api.exports import download_url
from app.services.jobs import Jobs, resource

router = APIRouter(prefix="/api/jobs", tags=["jobs"])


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
