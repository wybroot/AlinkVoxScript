import hashlib
import secrets
from collections.abc import Awaitable
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID, uuid4

import jwt
from redis.asyncio import Redis
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.core.security import hash_password, verify_password
from app.models import SystemSetting, User
from app.models.auth import RefreshToken
from app.services.audit import record
from app.services.auth import authenticate_user


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def user_info(user: User) -> dict[str, Any]:
    return {
        key: getattr(user, key)
        for key in ("id", "username", "display_name", "role", "must_change_password")
    }


class Sessions:
    def __init__(
        self,
        db: AsyncSession,
        redis: Redis,
        settings: Settings,
        *,
        ip: str = "",
        agent: str = "",
    ) -> None:
        self.db, self.redis, self.settings = db, redis, settings
        self.ip, self.agent = ip, agent

    def audit(
        self, action: str, user: UUID | None = None, *, target: UUID | None = None
    ) -> None:
        record(
            self.db,
            action,
            actor=user,
            target_type="user",
            target=target if target is not None else user,
            ip=self.ip,
            agent=self.agent,
        )

    async def lock(self, user_id: UUID) -> User:
        user = await self.db.scalar(
            select(User)
            .where(User.id == user_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if user is None:
            raise AppError(ErrorCode.AUTH_TOKEN_INVALID, "令牌无效")
        return user

    async def issue(self, user: User) -> dict[str, Any]:
        now = datetime.now(UTC)
        raw = secrets.token_urlsafe(48)
        sid = uuid4()
        self.db.add(
            RefreshToken(
                id=sid,
                user_id=user.id,
                token_hash=digest(raw),
                expires_at=now + timedelta(days=self.settings.refresh_token_ttl_days),
            )
        )
        access = jwt.encode(
            {
                "sub": str(user.id),
                "sid": str(sid),
                "type": "access",
                "iat": now,
                "exp": now + timedelta(minutes=self.settings.access_token_ttl_minutes),
            },
            self.settings.secret_key.get_secret_value(),
            algorithm="HS256",
        )
        await self.db.flush()
        return {"access_token": access, "refresh_token": raw, "user": user_info(user)}

    async def login(self, username: str, password: str) -> dict[str, Any]:
        key = "auth:login:" + digest(username + "\x00" + self.ip)
        # Transaction-scoped database lock serializes the Redis check/update
        # across API processes, without expiring during password verification.
        lock_id = int.from_bytes(
            hashlib.sha256(key.encode()).digest()[:8], "big", signed=True
        )
        await self.db.execute(select(func.pg_advisory_xact_lock(lock_id)))
        setting = await self.db.get(SystemSetting, "login_rate_limit")
        limit, minutes = map(
            int, (setting.value if setting else "5/5min").removesuffix("min").split("/")
        )
        if int(await self.redis.get(key) or 0) >= limit:
            self.audit("auth.login_failed")
            await self.db.commit()
            raise AppError(ErrorCode.RATE_LIMITED, "登录失败次数过多，请稍后重试")
        try:
            verified = await authenticate_user(self.db, username, password)
            user = await self.lock(verified.id)
            # Recheck after taking the lock: password/status may have changed.
            if user.status != "active":
                raise AppError(ErrorCode.ACCOUNT_DISABLED, "账号已禁用")
            if not await verify_password(password, user.password_hash):
                raise AppError(ErrorCode.AUTH_INVALID_CREDENTIALS, "用户名或密码错误")
        except AppError as exc:
            if exc.code == ErrorCode.AUTH_INVALID_CREDENTIALS:
                await cast(
                    Awaitable[Any],
                    self.redis.eval(
                        "local n=redis.call('INCR',KEYS[1]); "
                        "if n==1 then redis.call('EXPIRE',KEYS[1],ARGV[1]) "
                        "end; return n",
                        1,
                        key,
                        str(minutes * 60),
                    ),
                )
            self.audit("auth.login_failed")
            await self.db.commit()
            raise
        result = await self.issue(user)
        user.last_login_at = datetime.now(UTC)
        await self.redis.delete(key)
        self.audit("auth.login", user.id)
        await self.db.commit()
        return result

    async def refresh(self, raw: str) -> dict[str, Any]:
        token = await self.db.scalar(
            select(RefreshToken).where(RefreshToken.token_hash == digest(raw))
        )
        if token is None:
            raise AppError(ErrorCode.AUTH_TOKEN_INVALID, "刷新令牌无效")
        user = await self.lock(token.user_id)
        await self.db.refresh(token)
        if token.revoked_at is not None:
            await self.db.execute(
                update(RefreshToken)
                .where(
                    RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None)
                )
                .values(revoked_at=datetime.now(UTC))
            )
            self.audit("auth.refresh_reuse", user.id)
            await self.db.commit()  # Persist revocation even though response is 401.
            raise AppError(ErrorCode.AUTH_TOKEN_REVOKED, "刷新令牌已吊销")
        if token.expires_at <= datetime.now(UTC):
            raise AppError(ErrorCode.AUTH_TOKEN_INVALID, "刷新令牌已过期")
        if user.status != "active":
            raise AppError(ErrorCode.ACCOUNT_DISABLED, "账号已禁用")
        token.revoked_at = datetime.now(UTC)
        result = await self.issue(user)
        await self.db.commit()
        return result

    async def current(
        self, access: str, *, allow_password_change: bool = False
    ) -> tuple[User, RefreshToken]:
        try:
            payload = jwt.decode(
                access,
                self.settings.secret_key.get_secret_value(),
                algorithms=["HS256"],
                options={"require": ["sub", "sid", "type", "exp", "iat"]},
            )
            if (
                payload["type"] != "access"
                or not isinstance(payload["sub"], str)
                or not isinstance(payload["sid"], str)
            ):
                raise ValueError
            owner, sid = UUID(payload["sub"]), UUID(payload["sid"])
        except (jwt.PyJWTError, ValueError, TypeError, KeyError):
            raise AppError(
                ErrorCode.AUTH_TOKEN_INVALID, "访问令牌无效或已过期"
            ) from None
        user = await self.lock(owner)
        token = await self.db.get(RefreshToken, sid, populate_existing=True)
        if (
            token is None
            or token.user_id != owner
            or token.revoked_at is not None
            or token.expires_at <= datetime.now(UTC)
        ):
            raise AppError(ErrorCode.AUTH_TOKEN_REVOKED, "会话已吊销")
        if user.status != "active":
            raise AppError(ErrorCode.ACCOUNT_DISABLED, "账号已禁用")
        if user.must_change_password and not allow_password_change:
            raise AppError(ErrorCode.MUST_CHANGE_PASSWORD, "必须先修改密码")
        return user, token

    async def logout(self, access: str, raw: str) -> None:
        user, token = await self.current(access, allow_password_change=True)
        if not secrets.compare_digest(token.token_hash, digest(raw)):
            raise AppError(ErrorCode.AUTH_TOKEN_INVALID, "刷新令牌不属于当前会话")
        token.revoked_at = datetime.now(UTC)
        self.audit("auth.logout", user.id)
        await self.db.commit()

    async def change_password(self, access: str, old: str, new: str) -> None:
        user, current = await self.current(access, allow_password_change=True)
        if not await verify_password(old, user.password_hash):
            raise AppError(ErrorCode.AUTH_INVALID_CREDENTIALS, "原密码错误")
        user.password_hash = await hash_password(new)
        user.must_change_password = False
        user.updated_at = datetime.now(UTC)
        await self.db.execute(
            update(RefreshToken)
            .where(
                RefreshToken.user_id == user.id,
                RefreshToken.id != current.id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=datetime.now(UTC))
        )
        self.audit("auth.change_password", user.id)
        await self.db.commit()
