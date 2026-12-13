"""Administrator user operations; authorization/transaction belong to the request."""

import secrets
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert

from app.core.errors import AppError, ErrorCode
from app.core.security import hash_password
from app.models import RefreshToken, User
from app.services.sessions import Sessions, user_info
from app.services.users import validate_user_identity


def details(user: User) -> dict[str, Any]:
    return {
        **user_info(user),
        **{
            key: getattr(user, key)
            for key in ("status", "last_login_at", "created_at", "updated_at")
        },
    }


class AdminUsers:
    def __init__(self, service: Sessions, actor: User) -> None:
        self.service, self.actor = service, actor
        self.db = service.db

    async def listing(
        self, *, q: str, status: str | None, page: int, page_size: int
    ) -> dict[str, Any]:
        filters = []
        if q:
            filters.append(
                or_(
                    User.username.icontains(q, autoescape=True),
                    User.display_name.icontains(q, autoescape=True),
                )
            )
        if status is not None:
            filters.append(User.status == status)
        total = await self.db.scalar(
            select(func.count()).select_from(User).where(*filters)
        )
        users = await self.db.scalars(
            select(User)
            .where(*filters)
            .order_by(User.created_at.desc(), User.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return {
            "items": [details(user) for user in users],
            "total": total,
            "page": page,
            "page_size": page_size,
        }

    async def create(
        self, *, username: str, display_name: str, role: str, password: str | None
    ) -> dict[str, Any]:
        validate_user_identity(username, display_name)
        initial = password if password is not None else secrets.token_urlsafe(18)
        encoded = await hash_password(initial)
        user = await self.db.scalar(
            insert(User)
            .values(
                username=username,
                display_name=display_name,
                role=role,
                status="active",
                must_change_password=True,
                password_hash=encoded,
            )
            .on_conflict_do_nothing(index_elements=[User.username])
            .returning(User)
        )
        if user is None:
            raise AppError(ErrorCode.VERSION_CONFLICT, "用户名已存在")
        self.service.audit("admin.user.create", self.actor.id, target=user.id)
        await self.db.commit()
        return {**details(user), "initial_password": initial}

    async def target(self, user_id: UUID) -> User:
        user = await self.db.scalar(
            select(User)
            .where(User.id == user_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if user is None:
            raise AppError(ErrorCode.NOT_FOUND, "用户不存在")
        return user

    async def revoke(self, user_id: UUID) -> None:
        await self.db.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=datetime.now(UTC))
        )

    async def patch(self, user_id: UUID, changes: dict[str, Any]) -> dict[str, Any]:
        if user_id == self.actor.id and (
            changes.get("status") == "disabled" or changes.get("role") == "user"
        ):
            raise AppError(ErrorCode.FORBIDDEN, "不能禁用或降级自己")
        user = await self.target(user_id)
        if "display_name" in changes:
            validate_user_identity(user.username, changes["display_name"])
        revoke = changes.get("status") == "disabled" or (
            "role" in changes and changes["role"] != user.role
        )
        for field, value in changes.items():
            setattr(user, field, value)
        user.updated_at = datetime.now(UTC)
        if revoke:
            await self.revoke(user.id)
        self.service.audit("admin.user.update", self.actor.id, target=user.id)
        await self.db.commit()
        return details(user)

    async def reset(self, user_id: UUID) -> dict[str, str]:
        user = await self.target(user_id)
        initial = secrets.token_urlsafe(18)
        user.password_hash = await hash_password(initial)
        user.must_change_password = True
        user.updated_at = datetime.now(UTC)
        await self.revoke(user.id)
        self.service.audit("admin.user.reset_password", self.actor.id, target=user.id)
        await self.db.commit()
        return {"initial_password": initial}
