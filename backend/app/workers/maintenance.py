import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from celery.schedules import crontab
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import create_engine
from app.models import File
from app.services.media import cleanup_scratch
from app.services.storage.blob import create_stores, old_keys
from app.services.storage.service import StorageService

log = structlog.get_logger()


async def inspect_orphans(service: StorageService, now: datetime) -> int:
    backend = service.settings.storage_backend
    count = 0
    async for keys in old_keys(
        service.stores[backend], (now - timedelta(hours=24)).timestamp()
    ):
        registered = await service.db.scalars(
            select(File.object_key).where(
                File.storage == backend, File.object_key.in_(keys)
            )
        )
        for key in set(keys).difference(registered):
            log.warning("storage.orphan", storage=backend, object_key=key)
            count += 1
    return count


async def execute(
    settings: Settings, operation: str, *, dry_run: bool = False
) -> dict[str, Any]:
    engine = create_engine(settings)
    try:
        async with AsyncSession(engine) as db, db.begin():
            service = StorageService(db, create_stores(settings), settings)
            if operation == "stats":
                return await service.stats()
            if operation == "orphans":
                return {"orphans": await inspect_orphans(service, datetime.now(UTC))}
            if operation != "cleanup":
                raise ValueError(operation)
            if not await db.scalar(
                select(func.pg_try_advisory_xact_lock(0x564F58434C4E))
            ):
                return {"skipped": "already_running"}
            released = await service.cleanup(dry_run=dry_run)
            scratch = await cleanup_scratch(
                settings.storage_dir / "tmp", dry_run=dry_run
            )
            if dry_run:
                return {"would_release": released, "would_remove_scratch": scratch}
            return {"released_references": released, "scratch_removed": scratch}
    finally:
        await engine.dispose()


def register(app: Any, settings: Settings) -> None:
    name = "app.workers.maintenance.run"

    def run(operation: str, dry_run: bool = False) -> dict[str, Any]:
        result = asyncio.run(execute(settings, operation, dry_run=dry_run))
        log.info("storage.maintenance", operation=operation, **result)
        return result

    app.task(shared=False, name=name)(run)
    app.conf.beat_schedule = {
        "storage-cleanup": {
            "task": name,
            "schedule": crontab(minute=0),
            "args": ("cleanup",),
        },
        "storage-orphans": {
            "task": name,
            "schedule": crontab(hour=3, minute=30),
            "args": ("orphans",),
        },
    }
