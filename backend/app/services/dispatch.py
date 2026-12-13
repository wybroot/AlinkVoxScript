"""Recover unstarted committed jobs after a transient broker outage."""

import asyncio
from collections.abc import Awaitable, Callable
from uuid import UUID

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.config import Settings
from app.models import Job

Publisher = Callable[[UUID], Awaitable[None]]


async def publish_job(
    job_id: UUID, settings: Settings, *, kind: str = "transcribe"
) -> None:
    def send() -> None:
        from app.workers.celery_app import create_celery

        app = create_celery(settings)
        try:
            app.send_task(
                {
                    "export": "app.workers.export.file",
                    "summarize": "app.workers.summarize.generate",
                    "transcribe": "app.workers.transcribe.file",
                }[kind],
                args=[str(job_id)],
                task_id=str(job_id),
                queue="gpu" if kind == "transcribe" else "default",
                retry=False,
            )
        finally:
            app.close()

    await asyncio.to_thread(send)


async def try_publish(job_id: UUID, publish: Publisher) -> bool:
    try:
        await publish(job_id)
        return True
    except Exception as exc:
        structlog.get_logger().warning(
            "job_dispatch_deferred", error_type=type(exc).__name__
        )
        return False


async def dispatch_once(
    engine: AsyncEngine, publish: Publisher, *, kind: str = "transcribe"
) -> None:
    async with AsyncSession(engine) as db:
        ids = (
            await db.scalars(
                select(Job.id)
                .where(
                    Job.type == kind,
                    Job.status == "queued",
                    Job.started_at.is_(None),
                    Job.export_config.is_not(None)
                    if kind == "export"
                    else Job.engine_snapshot_encrypted.is_not(None),
                )
                .order_by(Job.priority.desc(), Job.created_at)
                .limit(20)
            )
        ).all()
    for job_id in ids:
        if not await try_publish(job_id, publish):
            break


async def dispatch_loop(
    engine: AsyncEngine,
    publish: Publisher,
    publish_export: Publisher,
    publish_summary: Publisher,
) -> None:
    while True:
        try:
            await dispatch_once(engine, publish)
            await dispatch_once(engine, publish_export, kind="export")
            await dispatch_once(engine, publish_summary, kind="summarize")
        except Exception as exc:
            structlog.get_logger().warning(
                "job_dispatch_unavailable", error_type=type(exc).__name__
            )
        await asyncio.sleep(10)
