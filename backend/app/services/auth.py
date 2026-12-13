"""Credential verification shared by the administrator seed and M1-2 login."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, ErrorCode
from app.core.security import DUMMY_PASSWORD_HASH, verify_password
from app.models import User


async def authenticate_user(
    session: AsyncSession, username: str, password: str
) -> User:
    user = await session.scalar(
        select(User)
        .where(User.username == username)
        .execution_options(populate_existing=True)
    )
    valid = await verify_password(
        password, user.password_hash if user is not None else DUMMY_PASSWORD_HASH
    )
    if user is None or not valid:
        raise AppError(ErrorCode.AUTH_INVALID_CREDENTIALS, "用户名或密码错误")
    if user.status != "active":
        raise AppError(ErrorCode.ACCOUNT_DISABLED, "账号已禁用")
    # must_change_password does not prevent login; M1-2 gates business access.
    return user
