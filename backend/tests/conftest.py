from collections.abc import AsyncIterator, Iterator
from typing import Any
from uuid import uuid4

import httpx
import pytest
from redis.asyncio import Redis
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.auth import CurrentUser
from app.core.config import Settings, get_settings
from app.main import create_app
from app.models import Base, User
from app.services.users import seed_admin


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


@pytest.fixture
async def auth_env(isolated_database: str) -> AsyncIterator[dict[str, Any]]:
    settings = get_settings()
    engine = create_async_engine(isolated_database)
    async with engine.begin() as connection:
        await connection.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    username = "auth-" + uuid4().hex
    async with factory.begin() as db:
        result = await seed_admin(
            db,
            username=username,
            display_name="Auth test",
            password="test-password-123",
        )
    redis = Redis.from_url(settings.redis_url.get_secret_value())
    app = create_app(settings)
    app.state.engine, app.state.redis = engine, redis

    @app.get("/api/protected-test")
    async def protected(user: CurrentUser) -> dict[str, str]:
        return {"id": str(user.id)}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield {
            "client": client,
            "factory": factory,
            "username": username,
            "owner": result.user_id,
            "settings": settings,
            "app": app,
            "redis": redis,
        }
    from app.services.sessions import digest

    async with factory() as db:
        usernames = (await db.scalars(select(User.username))).all()
    for name in usernames:
        for ip in ("127.0.0.1", "127.0.0.2"):
            await redis.delete("auth:login:" + digest(name + "\x00" + ip))
    await redis.aclose()
    await engine.dispose()
