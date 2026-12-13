import asyncio
import json
import sys
from types import SimpleNamespace
from uuid import UUID

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.core.errors import AppError
from app.models import EngineConfig
from app.services import engines
from app.services.engines import encrypt, seed_default, snapshot
from tests.test_jobs import jobs_env as jobs_env  # noqa: F401
from tests.test_transcription_pipeline import pipeline as pipeline  # noqa: F401

pytestmark = pytest.mark.integration


async def test_engine_seed_cli_is_idempotent_and_never_logs_secrets(
    pipeline, monkeypatch, capsys
):
    env = pipeline
    async with env["factory"].begin() as db:
        existing = await db.get(EngineConfig, env["engine_id"])
        await db.delete(existing)

    async def command(*args, **updates):
        monkeypatch.setattr(sys, "argv", ["engines", *args])
        settings = env["settings"].model_copy(
            update={
                "database_url": SecretStr(
                    updates.get(
                        "DATABASE_URL", env["settings"].database_url.get_secret_value()
                    )
                ),
                "fernet_key": SecretStr(
                    updates.get(
                        "FERNET_KEY", env["settings"].fernet_key.get_secret_value()
                    )
                ),
            }
        )
        monkeypatch.setattr(engines, "get_settings", lambda: settings)
        capsys.readouterr()
        code = await asyncio.to_thread(engines.main)
        output = capsys.readouterr()
        return SimpleNamespace(returncode=code, stdout=output.out, stderr=output.err)

    first = await command("--provider", "mock_asr")
    assert first.returncode == 0, first.stderr
    first_id = UUID(json.loads(first.stdout)["engine_id"])
    second = await command("--provider", "faster_whisper", "--model", "tiny")
    assert second.returncode == 0 and json.loads(second.stdout)["engine_id"] == str(
        first_id
    )
    async with env["factory"].begin() as db:
        config = (await db.scalars(select(EngineConfig))).one()
        assert config.provider == "mock_asr" and config.is_default
        assert await seed_default(db, env["settings"], "mock_asr", {}) is config
        await db.delete(config)
    failure = await command("--provider", "mock_asr", FERNET_KEY="invalid-private-key")
    assert failure.returncode == 1 and "FERNET_KEY" in failure.stderr
    assert "invalid-private-key" not in failure.stdout + failure.stderr
    bad_model = await command("--model", "../secret-model")
    assert (
        bad_model.returncode == 1
        and "../secret-model" not in bad_model.stdout + bad_model.stderr
    )
    no_database = await command(
        "--provider",
        "mock_asr",
        DATABASE_URL="postgresql+asyncpg://user:private-password@127.0.0.1:1/unused",
    )
    assert (
        no_database.returncode == 1
        and "private-password" not in no_database.stdout + no_database.stderr
    )


async def test_encrypted_configuration_rejects_non_object_json_and_invalid_schema(
    pipeline,
):
    from cryptography.fernet import Fernet

    env = pipeline
    key = env["settings"].fernet_key.get_secret_value()
    for value in (
        Fernet(key.encode()).encrypt(b"[]").decode(),
        encrypt(
            env["settings"], {"engine_id": "bad", "provider": "mock_asr", "config": {}}
        ),
    ):
        with pytest.raises(AppError):
            snapshot(env["settings"], value)
