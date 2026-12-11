import threading

import bcrypt
import pytest

from app.core.errors import AppError, ErrorCode
from app.core.security import hash_password, verify_password


@pytest.mark.parametrize(
    "password", ["test-password-123", "中文初始密码八个字", "a" * 72, "密" * 24]
)
async def test_bcrypt_roundtrip_random_salts_and_wrong_password(password: str) -> None:
    first, second = await hash_password(password), await hash_password(password)
    assert first.startswith("$2b$12$") and first != second
    assert password not in first
    assert await verify_password(password, first)
    assert await verify_password("wrong-password", first) is False


@pytest.mark.parametrize(
    "password",
    ["", "short-7", "a" * 73, "密" * 25, "\x00password", "bad\ud800password"],
)
async def test_new_password_validation_never_echoes_input(password: str) -> None:
    with pytest.raises(AppError) as error:
        await hash_password(password)
    assert error.value.code == ErrorCode.VALIDATION_ERROR
    assert error.value.detail == {}


async def test_verify_rejects_truncation_invalid_hash_and_invalid_encoding() -> None:
    encoded = await hash_password("a" * 72)
    assert await verify_password("a" * 72 + "suffix", encoded) is False
    assert await verify_password("密" * 25, encoded) is False
    assert await verify_password("bad\x00password", encoded) is False
    assert await verify_password("bad\ud800password", encoded) is False
    for stored in ["", "not-a-bcrypt-hash", "中文哈希"]:
        assert await verify_password("test-password", stored) is False


async def test_bcrypt_work_runs_outside_event_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    thread_ids: list[int] = []
    original_hash, original_check = bcrypt.hashpw, bcrypt.checkpw

    def tracked_hash(password: bytes, salt: bytes) -> bytes:
        thread_ids.append(threading.get_ident())
        return original_hash(password, salt)

    def tracked_check(password: bytes, password_hash: bytes) -> bool:
        thread_ids.append(threading.get_ident())
        return original_check(password, password_hash)

    monkeypatch.setattr(bcrypt, "hashpw", tracked_hash)
    monkeypatch.setattr(bcrypt, "checkpw", tracked_check)
    stored = await hash_password("test-password")
    assert await verify_password("test-password", stored)
    assert len(thread_ids) == 2
    assert all(identity != threading.get_ident() for identity in thread_ids)
