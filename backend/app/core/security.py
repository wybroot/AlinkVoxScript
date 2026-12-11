"""Password primitives; token issuance is added by M1-2."""

import asyncio

import bcrypt

from app.core.errors import AppError, ErrorCode

BCRYPT_ROUNDS = 12
# Public placeholder, not an account credential. Unknown users still incur a
# bcrypt check instead of returning before the expensive password operation.
DUMMY_PASSWORD_HASH = "$2b$12$z1L5CeyXxeS61iyHyJ8F4eJwX6SiFMIVgkNyxKM5a7wvNsxVk.K7u"


def validate_password(password: str) -> bytes:
    try:
        if not 8 <= len(password) <= 72 or "\x00" in password:
            raise ValueError
        encoded = password.encode("utf-8")
        if len(encoded) > 72:
            raise ValueError
    except (ValueError, UnicodeError):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "密码须至少 8 个字符，UTF-8 编码不超过 72 字节，且不含空字符",
        ) from None
    return encoded


async def hash_password(password: str) -> str:
    encoded = validate_password(password)

    def hash_value() -> str:
        return bcrypt.hashpw(encoded, bcrypt.gensalt(rounds=BCRYPT_ROUNDS)).decode(
            "ascii"
        )

    return await asyncio.to_thread(hash_value)


async def verify_password(password: str, password_hash: str) -> bool:
    # Never truncate: two passwords sharing their first 72 bytes must not match.
    if len(password) > 72:
        return False
    try:
        encoded = password.encode("utf-8")
        if len(encoded) > 72 or "\x00" in password:
            return False
        stored = password_hash.encode("ascii")
    except UnicodeError:
        return False
    try:
        return await asyncio.to_thread(bcrypt.checkpw, encoded, stored)
    except ValueError:
        # A damaged/legacy hash is a credential failure, never a server error.
        return False
