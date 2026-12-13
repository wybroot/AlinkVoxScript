from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr, ValidationError

from app import preflight
from app.core.config import Settings
from app.core.errors import AppError
from app.services.engines import seed_default


def production(**overrides: str) -> Settings:
    values = {
        "app_env": "prod",
        "secret_key": "s" * 40,
        "fernet_key": Fernet.generate_key().decode(),
        "database_url": "postgresql+asyncpg://user:private-value@postgres/test",
        "redis_url": "redis://redis",
        "storage_backend": "s3",
        "s3_secret_key": "private-value",
        "asr_service_url": "http://asr_service",
        "asr_service_token": "t" * 32,
    }
    return Settings(**(values | overrides))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("secret_key", "dev-only-change-this-key-at-least-32-bytes"),
        ("fernet_key", "ZGV2LW9ubHktZmVybmV0LWtleS1jaGFuZ2UtbWUhISE="),
        ("fernet_key", "private-value"),
        ("s3_secret_key", "minio-dev-password"),
        ("asr_service_token", ""),
    ],
)
def test_reject_unsafe_production(field: str, value: str) -> None:
    with pytest.raises(ValidationError) as error:
        production(**{field: value})
    assert "private-value" not in str(error.value)
    assert "input_value" not in str(error.value)


def test_preflight_exit(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(preflight, "get_settings", production)
    store = Mock()
    monkeypatch.setattr(preflight, "S3BlobStore", Mock(return_value=store))
    store.client.bucket_exists.return_value = False
    assert preflight.main() == 1
    store.client.bucket_exists.side_effect = RuntimeError("private-value")
    assert preflight.main() == 1
    assert "private-value" not in capsys.readouterr().err
    monkeypatch.setattr(preflight, "check", AsyncMock())
    assert preflight.main() == 0


@pytest.mark.integration
async def test_preflight_uses_saved_default(
    auth_env: dict[str, Any], isolated_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = production(database_url=isolated_database)
    store = Mock()
    monkeypatch.setattr(preflight, "S3BlobStore", Mock(return_value=store))
    with pytest.raises(AppError):
        await preflight.check(settings)
    async with auth_env["factory"].begin() as db:
        await seed_default(db, settings, "faster_whisper", {"model": "tiny"})
    remote, local = AsyncMock(), Mock()
    monkeypatch.setattr(preflight.RemoteEngine, "ensure_loaded", remote)
    monkeypatch.setattr(preflight.FasterWhisperEngine, "ensure_loaded", local)
    await preflight.check(settings)
    remote.assert_awaited_once()
    local.assert_not_called()
    settings.asr_service_url = ""
    settings.storage_backend = "local"
    await preflight.check(settings)
    local.assert_called_once()
    settings.fernet_key = SecretStr(Fernet.generate_key().decode())
    with pytest.raises(AppError):
        await preflight.check(settings)


@pytest.mark.integration
async def test_mock_is_not_ready(
    auth_env: dict[str, Any], isolated_database: str
) -> None:
    settings = production(database_url=isolated_database, storage_backend="local")
    async with auth_env["factory"].begin() as db:
        await seed_default(db, settings, "mock_asr", {})
    with pytest.raises(RuntimeError, match="unsupported"):
        await preflight.check(settings)
