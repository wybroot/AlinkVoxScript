import asyncio
import hashlib
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.models import Job
from app.services.jobs import FatalJobError, JobCanceled, Jobs, RetryJob


@dataclass(frozen=True)
class JobContext:
    job_id: UUID
    ref_id: UUID
    kind: str
    worker: str
    engine: AsyncEngine
    settings: Settings

    async def checkpoint(self, progress: int | None = None) -> None:
        if progress is not None and not 0 <= progress <= 99:
            raise ValueError("Progress must be between 0 and 99")
        async with AsyncSession(self.engine) as db, db.begin():
            query = select(Job).where(Job.id == self.job_id)
            if progress is not None:
                query = query.with_for_update()
            job = await db.scalar(query)
            if job is None or job.status != "running" or job.worker != self.worker:
                raise JobCanceled
            if progress is not None:
                job.progress = max(job.progress, progress)
                job.updated_at = datetime.now(UTC)


Handler = Callable[[JobContext], Coroutine[Any, Any, None]]


async def monitored(handler: Handler, context: JobContext) -> None:
    task = asyncio.create_task(handler(context))
    try:
        while True:
            await context.checkpoint()
            done, _ = await asyncio.wait({task}, timeout=1)
            if done:
                await task
                return
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def run_job(
    settings: Settings, job_id: UUID, handler: Handler, *, attempt: int, hostname: str
) -> None:
    engine = create_async_engine(
        settings.database_url.get_secret_value(), poolclass=NullPool
    )
    lock_id = int.from_bytes(
        hashlib.sha256(job_id.bytes).digest()[:8], "big", signed=True
    )
    worker = hostname[:80] + ":" + uuid4().hex
    try:
        async with engine.connect() as connection:
            locked = await connection.scalar(select(func.pg_try_advisory_lock(lock_id)))
            await connection.commit()
            if not locked:
                return
            try:
                async with (
                    AsyncSession(engine, expire_on_commit=False) as db,
                    db.begin(),
                ):
                    job = await Jobs(db).claim(job_id, worker)
                if job is None:
                    return
                context = JobContext(
                    job.id, job.ref_id, job.type, worker, engine, settings
                )
                status, error = "done", None
                retry = False
                try:
                    await monitored(handler, context)
                except JobCanceled:
                    return
                except Exception as exc:
                    if isinstance(exc, FatalJobError):
                        error = exc.code
                    elif isinstance(exc, AppError):
                        error = exc.code.value
                    else:
                        error = ErrorCode.INTERNAL_ERROR.value
                    retry = attempt == 0 and not isinstance(exc, FatalJobError)
                    status = "queued" if retry else "failed"
                async with AsyncSession(engine) as db, db.begin():
                    changed = await Jobs(db).finish(job_id, worker, status, error)
                if changed and retry:
                    raise RetryJob(error) from None
            finally:
                await connection.execute(select(func.pg_advisory_unlock(lock_id)))
                await connection.commit()
    finally:
        await engine.dispose()
