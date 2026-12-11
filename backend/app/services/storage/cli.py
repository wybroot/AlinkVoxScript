"""Administrative/manual storage operations before M4-9 adds scheduling."""

import argparse
import asyncio
import json

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.db import create_engine
from app.services.media import cleanup_scratch
from app.services.storage.blob import create_stores
from app.services.storage.service import StorageService


async def execute(operation: str) -> None:
    settings = get_settings()
    engine = create_engine(settings)
    try:
        async with AsyncSession(engine) as session, session.begin():
            service = StorageService(session, create_stores(settings), settings)
            if operation == "stats":
                print(json.dumps(await service.stats(), ensure_ascii=False))
            else:
                released = await service.cleanup()
                scratch = await cleanup_scratch(settings.storage_dir / "tmp")
                print(
                    json.dumps(
                        {"released_references": released, "scratch_removed": scratch}
                    )
                )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=["stats", "cleanup"])
    asyncio.run(execute(parser.parse_args().operation))
