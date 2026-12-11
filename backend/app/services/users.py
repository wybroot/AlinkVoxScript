from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, ErrorCode
from app.core.security import hash_password
from app.models import User


@dataclass(frozen=True)
class SeedAdminResult:
    user_id: UUID
    created: bool


def validate_user_identity(username: str, display_name: str) -> None:
    if (
        any(
            not value.strip()
            or len(value) > 64
            or any(ord(c) < 32 or ord(c) == 127 for c in value)
            for value in (username, display_name)
        )
        or username != username.strip()
    ):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "用户名和显示名须为 1–64 个字符且不含控制字符，用户名两端不能有空白",
        )


async def seed_admin(
    session: AsyncSession, *, username: str, display_name: str, password: str
) -> SeedAdminResult:
    """Caller commits. Unique username makes concurrent first-run seeds safe.

    Existing accounts are never promoted, re-enabled or reset by this command.
    """
    validate_user_identity(username, display_name)
    password_hash = await hash_password(password)
    user_id = await session.scalar(
        insert(User)
        .values(
            id=uuid4(),
            username=username,
            display_name=display_name,
            password_hash=password_hash,
            role="admin",
            status="active",
            must_change_password=True,
        )
        .on_conflict_do_nothing(index_elements=[User.username])
        .returning(User.id)
    )
    if user_id is not None:
        return SeedAdminResult(user_id=user_id, created=True)
    existing = await session.scalar(
        select(User)
        .where(User.username == username)
        .execution_options(populate_existing=True)
    )
    if existing is None or existing.role != "admin" or existing.status != "active":
        raise AppError(
            ErrorCode.VERSION_CONFLICT,
            "用户名已被非活动管理员账号占用；初始化不会修改已有账号",
        )
    return SeedAdminResult(user_id=existing.id, created=False)
