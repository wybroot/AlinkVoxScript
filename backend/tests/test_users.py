import asyncio
import io
import json
import os
import subprocess
import sys
from collections.abc import AsyncIterator
from unittest.mock import patch

import pytest
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.cli import main, read_password
from app.core.config import get_settings
from app.core.errors import AppError, ErrorCode
from app.core.security import verify_password
from app.dev_admin import bootstrap
from app.models import User
from app.services.auth import authenticate_user
from app.services.users import SeedAdminResult, seed_admin, validate_user_identity

PASSWORD = "seed-test-password-123"
OTHER_PASSWORD = "second-test-password-456"


@pytest.fixture
async def users_db(
    isolated_database: str,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(isolated_database)
    async with engine.begin() as connection:
        await connection.run_sync(User.__table__.create)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


@pytest.mark.integration
async def test_dev_bootstrap(users_db, isolated_database, tmp_path):
    settings = get_settings().model_copy(
        update={
            "database_url": SecretStr(isolated_database),
            "storage_dir": tmp_path,
            "app_env": "dev",
        }
    )
    path = tmp_path / "admin.password"
    with pytest.raises(RuntimeError):
        await bootstrap(settings.model_copy(update={"app_env": "prod"}))
    assert not path.exists()
    assert await bootstrap(settings)
    password = path.read_text().strip()
    assert path.stat().st_mode & 0o777 == 0o600
    async with users_db.begin() as db:
        admin = await authenticate_user(db, "admin", password)
        assert admin.must_change_password and admin.role == "admin"
        admin.must_change_password = False
    assert not await bootstrap(settings)
    assert path.read_text().strip() == password
    async with users_db.begin() as db:
        assert not (await authenticate_user(db, "admin", password)).must_change_password


@pytest.mark.integration
async def test_seed_admin_credentials_and_repeat_preserves_account(
    users_db: async_sessionmaker[AsyncSession],
) -> None:
    async with users_db.begin() as db:
        created = await seed_admin(
            db, username="admin", display_name="管理员", password=PASSWORD
        )
    async with users_db.begin() as db:
        user = await authenticate_user(db, "admin", PASSWORD)
        assert created.created is True and user.id == created.user_id
        assert (
            user.role == "admin"
            and user.status == "active"
            and user.must_change_password is True
        )
        assert user.display_name == "管理员" and user.password_hash != PASSWORD
        assert user.last_login_at is None  # JWT login records this in M1-2.
        original_hash = user.password_hash
        user.must_change_password = False
    async with users_db.begin() as db:
        existing = await seed_admin(
            db, username="admin", display_name="Changed", password=OTHER_PASSWORD
        )
        assert existing.created is False and existing.user_id == created.user_id
        user = await authenticate_user(db, "admin", PASSWORD)
        assert user.password_hash == original_hash
        assert user.display_name == "管理员" and user.must_change_password is False
        assert not await verify_password(OTHER_PASSWORD, user.password_hash)
        assert await db.scalar(select(func.count()).select_from(User)) == 1


@pytest.mark.integration
@pytest.mark.parametrize("role,status", [("user", "active"), ("admin", "disabled")])
async def test_seed_does_not_promote_or_enable_existing_accounts(
    users_db: async_sessionmaker[AsyncSession], role: str, status: str
) -> None:
    async with users_db.begin() as db:
        user = User(
            username="taken",
            display_name="Existing",
            password_hash="unchanged",
            role=role,
            status=status,
        )
        db.add(user)
    async with users_db.begin() as db:
        with pytest.raises(AppError) as error:
            await seed_admin(
                db, username="taken", display_name="Admin", password=PASSWORD
            )
        assert error.value.code == ErrorCode.VERSION_CONFLICT
    async with users_db.begin() as db:
        user = await db.scalar(select(User).where(User.username == "taken"))
        assert (user.role, user.status, user.password_hash) == (
            role,
            status,
            "unchanged",
        )


@pytest.mark.integration
async def test_seed_admin_concurrent_first_run(
    users_db: async_sessionmaker[AsyncSession],
) -> None:
    async def seed() -> SeedAdminResult:
        async with users_db.begin() as db:
            return await seed_admin(
                db, username="admin", display_name="Admin", password=PASSWORD
            )

    results = await asyncio.gather(seed(), seed())
    assert sorted(result.created for result in results) == [False, True]
    assert len({result.user_id for result in results}) == 1
    async with users_db.begin() as db:
        assert await db.scalar(select(func.count()).select_from(User)) == 1


@pytest.mark.integration
async def test_credential_failures_disabled_and_unknown_accounts(
    users_db: async_sessionmaker[AsyncSession],
) -> None:
    async with users_db.begin() as db:
        await seed_admin(db, username="admin", display_name="Admin", password=PASSWORD)
        for username, password in [
            ("admin", OTHER_PASSWORD),
            ("missing", PASSWORD),
            ("missing", "public-dummy-not-a-user-password"),
        ]:
            with pytest.raises(AppError) as error:
                await authenticate_user(db, username, password)
            assert error.value.code == ErrorCode.AUTH_INVALID_CREDENTIALS
            assert (
                error.value.message == "用户名或密码错误" and error.value.detail == {}
            )
        user = await db.scalar(select(User).where(User.username == "admin"))
        user.status = "disabled"
        await db.flush()
        with pytest.raises(AppError) as error:
            await authenticate_user(db, "admin", PASSWORD)
        assert error.value.code == ErrorCode.ACCOUNT_DISABLED
        with pytest.raises(AppError) as error:
            await authenticate_user(db, "admin", OTHER_PASSWORD)
        assert error.value.code == ErrorCode.AUTH_INVALID_CREDENTIALS


@pytest.mark.parametrize(
    "username,display_name",
    [
        ("", "Admin"),
        (" admin", "Admin"),
        ("a" * 65, "Admin"),
        ("admin", "  "),
        ("admin", "x" * 65),
        ("admin\n", "Admin"),
        ("admin", "bad\x00name"),
    ],
)
def test_user_identity_validation(username: str, display_name: str) -> None:
    with pytest.raises(AppError) as error:
        validate_user_identity(username, display_name)
    assert error.value.code == ErrorCode.VALIDATION_ERROR


@pytest.mark.integration
async def test_real_cli_stdin_idempotence_and_failure_without_secret_output(
    users_db: async_sessionmaker[AsyncSession], isolated_database: str
) -> None:
    command = [
        sys.executable,
        "-m",
        "app.cli",
        "seed-admin",
        "--username",
        "cli-admin",
        "--display-name",
        "CLI 管理员",
        "--password-stdin",
    ]

    async def run(password: str) -> subprocess.CompletedProcess[str]:
        return await asyncio.to_thread(
            subprocess.run,
            command,
            input=password + "\n",
            text=True,
            capture_output=True,
            env={**os.environ, "DATABASE_URL": isolated_database},
            timeout=20,
        )

    first, repeated = await run(PASSWORD), await run(OTHER_PASSWORD)
    assert first.returncode == repeated.returncode == 0
    assert json.loads(first.stdout)["created"] is True
    assert json.loads(repeated.stdout)["created"] is False
    assert json.loads(first.stdout)["user_id"] == json.loads(repeated.stdout)["user_id"]
    failed = await run("short")
    assert failed.returncode == 1
    assert json.loads(failed.stderr)["code"] == ErrorCode.VALIDATION_ERROR
    for response in [first, repeated, failed]:
        for secret in [PASSWORD, OTHER_PASSWORD, "short", "$2b$"]:
            assert secret not in response.stdout + response.stderr
    async with users_db.begin() as db:
        assert (await authenticate_user(db, "cli-admin", PASSWORD)).role == "admin"


def test_password_input_modes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO("  password with spaces  \r\n"))
    assert read_password(password_stdin=True) == "  password with spaces  "
    monkeypatch.setattr(sys, "stdin", io.StringIO("first-line\nsecond-line"))
    with pytest.raises(AppError, match="一行"):
        read_password(password_stdin=True)
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    with pytest.raises(AppError, match="无交互终端"):
        read_password(password_stdin=False)
    with patch("app.cli.sys.stdin.isatty", return_value=True):
        with patch("app.cli.getpass.getpass", side_effect=[PASSWORD, PASSWORD]):
            assert read_password(password_stdin=False) == PASSWORD
        with patch("app.cli.getpass.getpass", side_effect=[PASSWORD, OTHER_PASSWORD]):
            with pytest.raises(AppError, match="不一致"):
                read_password(password_stdin=False)


def test_cli_input_failure_is_safe(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO("bad\nsecond"))
    assert (
        main(
            [
                "seed-admin",
                "--username",
                "admin",
                "--display-name",
                "Admin",
                "--password-stdin",
            ]
        )
        == 1
    )
    result = capsys.readouterr()
    assert result.out == "" and "bad" not in result.err and "second" not in result.err


@pytest.mark.integration
async def test_cli_main_with_real_database(
    users_db: async_sessionmaker[AsyncSession],
    isolated_database: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from app import cli

    settings = get_settings().model_copy(
        update={"database_url": SecretStr(isolated_database)}
    )
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr(sys, "stdin", io.StringIO(PASSWORD + "\n"))
    args = [
        "seed-admin",
        "--username",
        "admin-main",
        "--display-name",
        "Main",
        "--password-stdin",
    ]
    assert await asyncio.to_thread(main, args) == 0
    output = capsys.readouterr()
    assert json.loads(output.out)["created"] is True and output.err == ""
    assert PASSWORD not in output.out
    async with users_db.begin() as db:
        assert (
            await authenticate_user(db, "admin-main", PASSWORD)
        ).must_change_password is True


@pytest.mark.parametrize(
    "failure,exit_code",
    [
        (ConnectionRefusedError("hidden-secret"), 1),
        (ValueError("hidden-secret"), 1),
        (EOFError(), 130),
    ],
)
def test_cli_operational_errors_are_sanitized(
    failure: Exception,
    exit_code: int,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from app import cli

    async def unavailable(**kwargs: str) -> SeedAdminResult:
        raise failure

    monkeypatch.setattr(sys, "stdin", io.StringIO(PASSWORD + "\n"))
    monkeypatch.setattr(cli, "initialize_admin", unavailable)
    assert (
        main(
            [
                "seed-admin",
                "--username",
                "admin",
                "--display-name",
                "Admin",
                "--password-stdin",
            ]
        )
        == exit_code
    )
    output = capsys.readouterr()
    assert output.out == ""
    assert "hidden-secret" not in output.err and PASSWORD not in output.err
