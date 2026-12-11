from collections.abc import Iterator
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import Settings, get_settings


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,
        secret_key="test-key-longer-than-thirty-two-bytes",
        database_url="postgresql+asyncpg://unused:unused@localhost/unused",
        redis_url="redis://localhost:1/0",
    )


@pytest.fixture
def isolated_database() -> Iterator[str]:
    import asyncio

    settings = get_settings()
    admin_url = settings.database_url.get_secret_value()
    database_name = "sprint0_test_" + uuid4().hex
    test_url = admin_url.rsplit("/", 1)[0] + "/" + database_name

    async def execute(statement: str) -> None:
        engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
        try:
            async with engine.connect() as connection:
                # Identifier is generated internally from UUID hex only.
                await connection.execute(text(statement))
        finally:
            await engine.dispose()

    asyncio.run(execute(f'CREATE DATABASE "{database_name}"'))
    try:
        yield test_url
    finally:
        asyncio.run(execute(f'DROP DATABASE "{database_name}" WITH (FORCE)'))
