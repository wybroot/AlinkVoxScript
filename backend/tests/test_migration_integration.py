"""Run against an isolated database; never downgrade a developer database."""

import os
import subprocess
from collections.abc import Iterator
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import get_settings
from app.models import User

pytestmark = pytest.mark.integration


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


def migrate(url: str, *args: str) -> None:
    subprocess.run(
        ["alembic", *args], env={**os.environ, "DATABASE_URL": url}, check=True
    )


async def test_migration_roundtrip_and_user_constraints(isolated_database: str) -> None:
    url = isolated_database
    migrate(url, "upgrade", "head")
    migrate(url, "check")
    engine = create_async_engine(url)
    try:
        async with engine.begin() as connection:
            row = (
                await connection.execute(
                    User.__table__.insert()
                    .values(
                        username="test-user",
                        display_name="测试用户",
                        password_hash="not-a-real-hash",
                    )
                    .returning(
                        User.id,
                        User.role,
                        User.status,
                        User.must_change_password,
                        User.created_at,
                    )
                )
            ).one()
            assert row.id is not None
            assert (row.role, row.status, row.must_change_password) == (
                "user",
                "active",
                True,
            )
            assert row.created_at.utcoffset().total_seconds() == 0
        for values in [
            {"username": "test-user"},
            {"username": "invalid-role", "role": "root"},
            {"username": "invalid-status", "status": "removed"},
        ]:
            with pytest.raises(IntegrityError):
                async with engine.begin() as connection:
                    await connection.execute(
                        User.__table__.insert().values(
                            display_name="测试", password_hash="hash", **values
                        )
                    )
    finally:
        await engine.dispose()
    migrate(url, "downgrade", "base")
    migrate(url, "upgrade", "head")
