from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import and_, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, ErrorCode
from app.models import Job, LiveSession, Summary, Transcript
from app.services.audit import record
from app.services.transcript_access import permitted


class JobCanceled(Exception):
    pass


class FatalJobError(Exception):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class RetryJob(Exception):
    """Only a public error code crosses the Celery retry boundary."""


def resource(job: Job) -> dict[str, Any]:
    return {
        key: getattr(job, key)
        for key in (
            "id",
            "type",
            "ref_id",
            "status",
            "progress",
            "error",
            "priority",
            "started_at",
            "finished_at",
            "created_at",
            "updated_at",
        )
    }


class Jobs:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def create(self, kind: str, ref_id: UUID, *, priority: int = 0) -> Job:
        job = Job(id=uuid4(), type=kind, ref_id=ref_id, priority=priority)
        self.db.add(job)
        await self.db.flush()
        return job

    async def owned(self, owner: UUID, job_id: UUID, *, lock: bool = False) -> Job:
        query = select(Job).where(
            Job.id == job_id,
            or_(
                and_(Job.type.in_(["export", "summarize"]), Job.requested_by == owner),
                and_(
                    Job.type == "transcribe",
                    exists(
                        select(Transcript.id).where(
                            Transcript.id == Job.ref_id,
                            Transcript.owner_id == owner,
                            Transcript.deleted_at.is_(None),
                        )
                    ),
                ),
                and_(
                    Job.type == "live_finalize",
                    exists(
                        select(LiveSession.id).where(
                            LiveSession.id == Job.ref_id,
                            LiveSession.host_id == owner,
                        )
                    ),
                ),
            ),
        )
        if lock:
            query = query.with_for_update(of=Job)
        job = await self.db.scalar(query.execution_options(populate_existing=True))
        if job is None:
            raise AppError(ErrorCode.NOT_FOUND, "任务不存在")
        if job.type == "export":
            await permitted(self.db, job.ref_id, owner)
        if job.type == "summarize":
            summary = await self.db.get(Summary, job.ref_id)
            if not summary:
                raise AppError(ErrorCode.NOT_FOUND, "摘要不存在")
            await permitted(self.db, summary.transcript_id, owner)
        return job

    async def cancel(self, owner: UUID, job_id: UUID) -> Job:
        job = await self.owned(owner, job_id, lock=True)
        if job.type not in {"transcribe", "export"} or job.status not in {
            "queued",
            "running",
        }:
            raise AppError(ErrorCode.VERSION_CONFLICT, "任务已结束，不能取消")
        job.status, job.finished_at, job.updated_at = (
            "canceled",
            datetime.now(UTC),
            datetime.now(UTC),
        )
        transcript = (
            await self.db.get(Transcript, job.ref_id)
            if job.type == "transcribe"
            else None
        )
        if transcript is not None:
            transcript.status, transcript.updated_at = "failed", datetime.now(UTC)
        await self.db.flush()
        return job

    async def claim(self, job_id: UUID, worker: str) -> Job | None:
        job = await self.db.scalar(
            select(Job).where(Job.id == job_id).with_for_update()
        )
        if job is None or job.status not in {"queued", "running"}:
            return None
        job.status, job.worker = "running", worker
        job.progress, job.error = 0, None
        job.started_at = job.started_at or datetime.now(UTC)
        job.finished_at, job.updated_at = None, datetime.now(UTC)
        if job.type == "summarize":
            summary = await self.db.get(Summary, job.ref_id)
            if summary:
                summary.status, summary.updated_at = job.status, job.updated_at
        if job.type == "transcribe":
            transcript = await self.db.get(Transcript, job.ref_id)
            if transcript is not None and transcript.deleted_at is None:
                transcript.status, transcript.updated_at = (
                    "processing",
                    datetime.now(UTC),
                )
        await self.db.flush()
        return job

    async def finish(
        self, job_id: UUID, worker: str, status: str, error: str | None = None
    ) -> bool:
        job = await self.db.scalar(
            select(Job).where(Job.id == job_id).with_for_update()
        )
        if job is None or job.status != "running" or job.worker != worker:
            return False
        job.status, job.error, job.updated_at = status, error, datetime.now(UTC)
        if job.type == "summarize":
            summary = await self.db.get(Summary, job.ref_id)
            if summary:
                summary.status, summary.updated_at = status, job.updated_at
        job.finished_at = None if status == "queued" else datetime.now(UTC)
        if status == "done":
            job.progress = 100
        elif status == "failed":
            log = record(
                self.db,
                "job.failed",
                actor=job.requested_by,
                target_type="job",
                target=job.id,
            )
            log.detail = {
                "type": job.type,
                "error": error
                if error in ErrorCode.__members__
                else ErrorCode.INTERNAL_ERROR.value,
            }
        elif status == "queued":
            job.progress = 0
        if job.type == "transcribe" and status in {"queued", "done", "failed"}:
            transcript = await self.db.get(Transcript, job.ref_id)
            if transcript is not None:
                transcript.status, transcript.updated_at = status, datetime.now(UTC)
        await self.db.flush()
        return True
