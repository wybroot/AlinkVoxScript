import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import httpx
import jwt
import pytest
from sqlalchemy import func, select

from app.models import AuditLog, RefreshToken, User

pytestmark = pytest.mark.integration
PASSWORD = "test-password-123"
NEW = "new-password-456"


async def login(env: dict[str, Any], password: str = PASSWORD) -> httpx.Response:
    return await env["client"].post(
        "/api/auth/login", json={"username": env["username"], "password": password}
    )


def header(session: dict[str, Any]) -> dict[str, str]:
    return {"Authorization": "Bearer " + session["access_token"]}


async def test_login_change_password_me_and_logout(auth_env: dict[str, Any]) -> None:
    env, client = auth_env, auth_env["client"]
    response = await login(env)
    assert response.status_code == 200
    session = response.json()
    assert session["user"]["must_change_password"] is True
    claims = jwt.decode(
        session["access_token"],
        env["settings"].secret_key.get_secret_value(),
        algorithms=["HS256"],
    )
    assert claims["exp"] - claims["iat"] == 15 * 60
    assert claims["sub"] == str(env["owner"]) and claims["type"] == "access"
    assert "password_hash" not in response.text and PASSWORD not in response.text
    assert (await client.get("/api/auth/me", headers=header(session))).json()[
        "code"
    ] == "MUST_CHANGE_PASSWORD"
    assert (await client.get("/api/protected-test", headers=header(session))).json()[
        "code"
    ] == "MUST_CHANGE_PASSWORD"
    assert (
        await client.post(
            "/api/auth/change-password",
            headers=header(session),
            json={"old_password": "wrong", "new_password": NEW},
        )
    ).status_code == 401
    assert (
        await client.post(
            "/api/auth/change-password",
            headers=header(session),
            json={"old_password": PASSWORD, "new_password": "short"},
        )
    ).status_code == 422
    assert (
        await client.post(
            "/api/auth/change-password",
            headers=header(session),
            json={"old_password": PASSWORD, "new_password": NEW},
        )
    ).status_code == 204
    assert (await client.get("/api/auth/me", headers=header(session))).json()[
        "must_change_password"
    ] is False
    assert (
        await client.get("/api/protected-test", headers=header(session))
    ).json() == {"id": str(env["owner"])}
    assert (await login(env)).status_code == 401
    assert (await login(env, NEW)).status_code == 200
    assert (
        await client.post(
            "/api/auth/logout", headers=header(session), json={"refresh_token": "wrong"}
        )
    ).status_code == 401
    assert (
        await client.post(
            "/api/auth/logout",
            headers=header(session),
            json={"refresh_token": session["refresh_token"]},
        )
    ).status_code == 204
    assert (
        await client.get("/api/auth/me", headers=header(session))
    ).status_code == 401
    async with env["factory"].begin() as db:
        user = await db.get(User, env["owner"])
        assert user.last_login_at is not None and user.must_change_password is False
        actions = set((await db.scalars(select(AuditLog.action))).all())
        assert {
            "auth.login",
            "auth.login_failed",
            "auth.change_password",
            "auth.logout",
        } <= actions
        rows = list((await db.scalars(select(RefreshToken))).all())
        from app.services.sessions import digest

        row = next(r for r in rows if str(r.id) == claims["sid"])
        assert row.token_hash == digest(session["refresh_token"])
        assert 0 <= row.expires_at.timestamp() - claims["iat"] - 7 * 86400 < 1
        assert all(
            row.token_hash not in {session["refresh_token"], session["access_token"]}
            for row in rows
        )


async def test_refresh_rotation_reuse_revokes_all_sessions(
    auth_env: dict[str, Any],
) -> None:
    env, client = auth_env, auth_env["client"]
    first, other = (await login(env)).json(), (await login(env)).json()
    response = await client.post(
        "/api/auth/refresh", json={"refresh_token": first["refresh_token"]}
    )
    assert response.status_code == 200
    rotated = response.json()
    assert rotated["refresh_token"] != first["refresh_token"]
    assert (await client.get("/api/auth/me", headers=header(first))).status_code == 401
    assert (
        await client.post(
            "/api/auth/refresh", json={"refresh_token": first["refresh_token"]}
        )
    ).json()["code"] == "AUTH_TOKEN_REVOKED"
    for value in [rotated, other]:
        assert (
            await client.get("/api/auth/me", headers=header(value))
        ).status_code == 401
    async with env["factory"].begin() as db:
        assert (
            await db.scalar(
                select(func.count())
                .select_from(RefreshToken)
                .where(RefreshToken.revoked_at.is_(None))
            )
            == 0
        )
        assert (
            await db.scalar(
                select(func.count())
                .select_from(AuditLog)
                .where(AuditLog.action == "auth.refresh_reuse")
            )
            == 1
        )


async def test_login_limit_concurrent_and_reset(auth_env: dict[str, Any]) -> None:
    env = auth_env
    results = await asyncio.gather(*(login(env, "wrong-password") for _ in range(6)))
    assert sorted(r.status_code for r in results) == [401] * 5 + [429]
    assert (await login(env)).status_code == 429
    async with env["factory"].begin() as db:
        assert (
            await db.scalar(
                select(func.count())
                .select_from(AuditLog)
                .where(AuditLog.action == "auth.login_failed")
            )
            == 7
        )


async def test_success_clears_failed_counter(auth_env: dict[str, Any]) -> None:
    env = auth_env
    for _ in range(4):
        assert (await login(env, "wrong")).status_code == 401
    assert (await login(env)).status_code == 200
    for _ in range(5):
        assert (await login(env, "wrong")).status_code == 401


async def test_invalid_expired_disabled_and_cross_token_types(
    auth_env: dict[str, Any],
) -> None:
    env, client = auth_env, auth_env["client"]
    session = (await login(env)).json()
    assert (await client.get("/api/auth/me")).status_code == 401
    assert (
        await client.get("/api/auth/me", headers={"Authorization": "Bearer forged"})
    ).status_code == 401
    assert (
        await client.get(
            "/api/auth/me",
            headers={"Authorization": "Bearer " + session["refresh_token"]},
        )
    ).status_code == 401
    assert (
        await client.post("/api/auth/refresh", json={"refresh_token": "unknown"})
    ).status_code == 401
    payload = jwt.decode(
        session["access_token"],
        env["settings"].secret_key.get_secret_value(),
        algorithms=["HS256"],
    )
    for fields in [
        {"exp": datetime.now(UTC) - timedelta(seconds=1)},
        {"sub": "invalid"},
        {"type": "refresh"},
        {"sub": str(uuid4())},
        {"sid": str(uuid4())},
        {"sid": 123},
    ]:
        token = jwt.encode(
            {**payload, **fields},
            env["settings"].secret_key.get_secret_value(),
            algorithm="HS256",
        )
        assert (
            await client.get(
                "/api/auth/me", headers={"Authorization": "Bearer " + token}
            )
        ).status_code == 401
    async with env["factory"].begin() as db:
        row = await db.scalar(select(RefreshToken))
        row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    assert (
        await client.post(
            "/api/auth/refresh", json={"refresh_token": session["refresh_token"]}
        )
    ).status_code == 401
    session = (await login(env)).json()
    async with env["factory"].begin() as db:
        user = await db.get(User, env["owner"])
        user.status = "disabled"
    assert (await login(env)).status_code == 403
    assert (
        await client.post(
            "/api/auth/refresh", json={"refresh_token": session["refresh_token"]}
        )
    ).status_code == 403
    assert (
        await client.get("/api/auth/me", headers=header(session))
    ).status_code == 403


async def test_parallel_refresh_and_password_change_revoke_other_session(
    auth_env: dict[str, Any],
) -> None:
    env, client = auth_env, auth_env["client"]
    first = (await login(env)).json()
    results = await asyncio.gather(
        *(
            client.post(
                "/api/auth/refresh", json={"refresh_token": first["refresh_token"]}
            )
            for _ in range(2)
        )
    )
    assert sorted(r.status_code for r in results) == [200, 401]
    winner = next(r.json() for r in results if r.status_code == 200)
    assert (await client.get("/api/auth/me", headers=header(winner))).status_code == 401
    first, other = (await login(env)).json(), (await login(env)).json()
    assert (
        await client.post(
            "/api/auth/change-password",
            headers=header(first),
            json={"old_password": PASSWORD, "new_password": NEW},
        )
    ).status_code == 204
    assert (await client.get("/api/auth/me", headers=header(other))).status_code == 401
    assert (await client.get("/api/auth/me", headers=header(first))).status_code == 200


async def test_rate_limit_expiry_peer_ip_and_forwarded_header(
    auth_env: dict[str, Any],
) -> None:
    from app.services.sessions import digest

    env, client = auth_env, auth_env["client"]
    for _ in range(5):
        assert (await login(env, "wrong")).status_code == 401
    key = "auth:login:" + digest(env["username"] + "\x00" + "127.0.0.1")
    assert 0 < await env["redis"].ttl(key) <= 300
    assert (
        await client.post(
            "/api/auth/login",
            headers={"X-Forwarded-For": "127.0.0.2"},
            json={"username": env["username"], "password": PASSWORD},
        )
    ).status_code == 429
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=env["app"], client=("127.0.0.2", 123)),
        base_url="http://test",
    ) as other:
        session = (
            await other.post(
                "/api/auth/login",
                json={"username": env["username"], "password": PASSWORD},
            )
        ).json()
        # Logout is permitted while the first-password-change flag is still set.
        assert (
            await other.post(
                "/api/auth/logout",
                headers=header(session),
                json={"refresh_token": session["refresh_token"]},
            )
        ).status_code == 204
    await env["redis"].expire(key, -1)  # Exercise actual expiry without waiting 300s.
    assert (await login(env)).status_code == 200
