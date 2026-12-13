"""Run against an isolated database; never downgrade a developer database."""

import os
import subprocess

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from app.models import SummaryTemplate, SystemSetting, User

pytestmark = pytest.mark.integration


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
            default = await connection.scalar(
                select(SystemSetting.value).where(
                    SystemSetting.key == "streaming_strategy"
                )
            )
            assert default == "fixed_window"
            names = await connection.scalars(
                select(SummaryTemplate.name).order_by(SummaryTemplate.id)
            )
            assert list(names) == ["会议纪要", "待办提取", "关键词"]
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
