"""First-run setup for the development Compose project only."""

import asyncio
import secrets
from pathlib import Path
from tempfile import NamedTemporaryFile

from alembic.config import Config
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from alembic import command
from app.core.config import Settings, get_settings
from app.core.db import create_engine
from app.models import User
from app.services.users import seed_admin


def write_password(directory: Path, password: str) -> None:
    with NamedTemporaryFile(mode="w", dir=directory, delete=False) as tmp:
        tmp.write(password + "\n")
    Path(tmp.name).replace(directory / "admin.password")


async def bootstrap(settings: Settings) -> bool:
    if settings.app_env != "dev":
        raise RuntimeError("仅允许在开发环境初始化")
    engine = create_engine(settings)
    try:
        async with AsyncSession(engine) as db, db.begin():
            if await db.scalar(select(User.id).limit(1)) is not None:
                return False
            password = secrets.token_urlsafe(15)
            result = await seed_admin(
                db, username="admin", display_name="管理员", password=password
            )
            if not result.created:
                return False
            # Publish the private file before commit so a write failure rolls
            # back the account instead of leaving an unusable installation.
            await asyncio.to_thread(write_password, settings.storage_dir, password)
            return True
    finally:
        await engine.dispose()


def main() -> None:
    settings = get_settings()
    if settings.app_env != "dev":
        raise RuntimeError("仅允许在开发环境初始化")
    command.upgrade(Config("alembic.ini"), "head")
    if asyncio.run(bootstrap(settings)):
        print("已创建 admin。请在 API 容器内读取 /data/admin.password 并在首登时改密。")


if __name__ == "__main__":
    main()
