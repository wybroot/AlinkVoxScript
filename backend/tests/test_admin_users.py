import asyncio
import json
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.models import AuditLog, RefreshToken, User

pytestmark = pytest.mark.integration
BASE = "/api/admin/users"
ADMIN_PASSWORD = "admin-changed-password-123"
PASSWORD = "member-initial-password-456"
CHANGED = "member-changed-password-789"


def header(tokens: dict[str, Any]) -> dict[str, str]:
    return {"Authorization": "Bearer " + tokens["access_token"]}


async def login(env: dict[str, Any], username: str, password: str) -> dict[str, Any]:
    response = await env["client"].post(
        "/api/auth/login", json={"username": username, "password": password}
    )
    assert response.status_code == 200
    return response.json()


async def change(
    env: dict[str, Any], token: dict[str, Any], old: str, new: str
) -> None:
    response = await env["client"].post(
        "/api/auth/change-password",
        headers=header(token),
        json={"old_password": old, "new_password": new},
    )
    assert response.status_code == 204


@pytest.fixture
async def admin_env(auth_env: dict[str, Any]) -> dict[str, Any]:
    env = auth_env
    token = await login(env, env["username"], "test-password-123")
    await change(env, token, "test-password-123", ADMIN_PASSWORD)
    env["headers"] = header(token)
    env["admin_token"] = token
    return env


async def create(env: dict[str, Any], username: str, **fields: Any) -> dict[str, Any]:
    response = await env["client"].post(
        BASE,
        headers=env["headers"],
        json={"username": username, "display_name": username, "role": "user", **fields},
    )
    assert response.status_code == 201
    assert response.headers["cache-control"] == "no-store"
    assert "password_hash" not in response.text
    return response.json()


async def test_account_lifecycle_and_atomic_audit(admin_env: dict[str, Any]) -> None:
    env, client = admin_env, admin_env["client"]
    created = await create(env, "member", initial_password=PASSWORD)
    user_id = created["id"]
    assert created["initial_password"] == PASSWORD
    assert created["status"] == "active" and created["must_change_password"] is True
    token = await login(env, "member", PASSWORD)
    assert (await client.get("/api/protected-test", headers=header(token))).json()[
        "code"
    ] == "MUST_CHANGE_PASSWORD"
    await change(env, token, PASSWORD, CHANGED)
    assert (
        await client.get("/api/protected-test", headers=header(token))
    ).status_code == 200
    response = await client.patch(
        BASE + "/" + user_id, headers=env["headers"], json={"status": "disabled"}
    )
    assert response.status_code == 200 and response.json()["status"] == "disabled"
    assert (await client.get("/api/auth/me", headers=header(token))).status_code == 401
    assert (
        await client.post(
            "/api/auth/login", json={"username": "member", "password": CHANGED}
        )
    ).json()["code"] == "ACCOUNT_DISABLED"
    assert (
        await client.post(
            "/api/auth/refresh", json={"refresh_token": token["refresh_token"]}
        )
    ).status_code == 401
    assert (
        await client.patch(
            BASE + "/" + user_id, headers=env["headers"], json={"status": "active"}
        )
    ).status_code == 200
    assert (await client.get("/api/auth/me", headers=header(token))).status_code == 401
    token = await login(env, "member", CHANGED)
    reset = await client.post(
        BASE + "/" + user_id + "/reset-password", headers=env["headers"]
    )
    assert reset.status_code == 200 and reset.headers["cache-control"] == "no-store"
    temporary = reset.json()["initial_password"]
    assert temporary not in {PASSWORD, CHANGED} and len(temporary) >= 8
    assert (await client.get("/api/auth/me", headers=header(token))).status_code == 401
    assert (
        await client.post(
            "/api/auth/login", json={"username": "member", "password": CHANGED}
        )
    ).status_code == 401
    token = await login(env, "member", temporary)
    assert token["user"]["must_change_password"] is True
    await change(env, token, temporary, CHANGED)
    assert (await client.get("/api/auth/me", headers=header(token))).status_code == 200
    async with env["factory"].begin() as db:
        events = list(
            (
                await db.scalars(
                    select(AuditLog).where(AuditLog.action.like("admin.user.%"))
                )
            ).all()
        )
        assert sorted(event.action for event in events) == [
            "admin.user.create",
            "admin.user.reset_password",
            "admin.user.update",
            "admin.user.update",
        ]
        assert all(
            str(event.actor_id) == str(env["owner"]) and str(event.target_id) == user_id
            for event in events
        )
        assert all(
            secret not in json.dumps(event.detail or {})
            for event in events
            for secret in [PASSWORD, CHANGED, temporary]
        )
        # Disabled and reset sessions stay revoked after the account is enabled.
        assert (
            await db.scalar(
                select(func.count())
                .select_from(RefreshToken)
                .where(RefreshToken.revoked_at.is_not(None))
            )
            >= 2
        )


async def test_list_search_pagination_and_role_changes(
    admin_env: dict[str, Any],
) -> None:
    env, client = admin_env, admin_env["client"]
    first = await create(env, "member", display_name="测试百分%_\\用户")
    await create(env, "other")
    token = await login(env, "member", first["initial_password"])
    await change(env, token, first["initial_password"], CHANGED)
    response = await client.get(BASE, headers=env["headers"], params={"page_size": 2})
    result = response.json()
    assert result["total"] == 3 and result["page"] == 1 and result["page_size"] == 2
    second = (
        await client.get(
            BASE, headers=env["headers"], params={"page": 2, "page_size": 2}
        )
    ).json()
    assert len(second["items"]) == 1
    assert {x["id"] for x in result["items"]}.isdisjoint(
        {x["id"] for x in second["items"]}
    )
    assert (
        "initial_password" not in response.text and "password_hash" not in response.text
    )
    for query in ["MEMBER", "百分", "%_\\"]:
        result = (
            await client.get(BASE, headers=env["headers"], params={"q": query})
        ).json()
        assert result["total"] == 1 and result["items"][0]["id"] == first["id"]
    assert (
        await client.get(BASE, headers=env["headers"], params={"status": "disabled"})
    ).json()["total"] == 0
    assert (await client.get(BASE, headers=env["headers"], params={"page": 99})).json()[
        "items"
    ] == []
    target = BASE + "/" + first["id"]
    assert (
        await client.patch(
            target,
            headers=env["headers"],
            json={"display_name": "新显示名", "role": "admin"},
        )
    ).status_code == 200
    assert (await client.get(BASE, headers=header(token))).status_code == 401
    token = await login(env, "member", CHANGED)
    assert (await client.get(BASE, headers=header(token))).status_code == 200
    assert (
        await client.patch(target, headers=env["headers"], json={"role": "user"})
    ).status_code == 200
    assert (await client.get(BASE, headers=header(token))).status_code == 401
    token = await login(env, "member", CHANGED)
    assert (await client.get(BASE, headers=header(token))).json()["code"] == "FORBIDDEN"


async def test_all_routes_reject_anonymous_regular_and_first_login(
    admin_env: dict[str, Any],
) -> None:
    env, client = admin_env, admin_env["client"]
    user = await create(env, "ordinary")
    token = await login(env, "ordinary", user["initial_password"])
    requests = [
        ("GET", BASE, None),
        (
            "POST",
            BASE,
            {"username": "denied", "display_name": "Denied", "role": "admin"},
        ),
        ("PATCH", BASE + "/" + str(env["owner"]), {"status": "disabled"}),
        ("POST", BASE + "/" + str(env["owner"]) + "/reset-password", None),
    ]
    for method, url, body in requests:
        assert (await client.request(method, url, json=body)).status_code == 401
        response = await client.request(method, url, headers=header(token), json=body)
        assert (
            response.status_code == 403
            and response.json()["code"] == "MUST_CHANGE_PASSWORD"
        )
    await change(env, token, user["initial_password"], CHANGED)
    for method, url, body in requests:
        response = await client.request(method, url, headers=header(token), json=body)
        assert response.status_code == 403 and response.json()["code"] == "FORBIDDEN"


async def test_self_protection_validation_and_missing_target(
    admin_env: dict[str, Any],
) -> None:
    env, client = admin_env, admin_env["client"]
    own = BASE + "/" + str(env["owner"])
    for changes in [{"status": "disabled"}, {"role": "user"}]:
        assert (
            await client.patch(own, headers=env["headers"], json=changes)
        ).status_code == 403
    assert (
        await client.patch(
            own,
            headers=env["headers"],
            json={"display_name": "新的管理员", "role": "admin", "status": "active"},
        )
    ).status_code == 200
    for body in [
        {},
        {"display_name": None},
        {"role": "invalid"},
        {"status": "invalid"},
        {"username": "immutable"},
        {"display_name": "  "},
        {"display_name": "bad\nname"},
    ]:
        assert (
            await client.patch(own, headers=env["headers"], json=body)
        ).status_code == 422
    for fields in [
        {"username": " space"},
        {"display_name": "  "},
        {"role": "root"},
        {"initial_password": "short"},
        {"initial_password": "密" * 25},
        {"status": "active"},
    ]:
        response = await client.post(
            BASE,
            headers=env["headers"],
            json={
                "username": "invalid",
                "display_name": "Invalid",
                "role": "user",
                **fields,
            },
        )
        assert response.status_code == 422
        assert "password_hash" not in response.text and "密" * 25 not in response.text
    for params in [{"page": 0}, {"page_size": 101}, {"status": "invalid"}]:
        assert (
            await client.get(BASE, headers=env["headers"], params=params)
        ).status_code == 422
    missing = BASE + "/" + str(uuid4())
    assert (
        await client.patch(missing, headers=env["headers"], json={"status": "disabled"})
    ).status_code == 404
    assert (
        await client.post(missing + "/reset-password", headers=env["headers"])
    ).status_code == 404
    assert (
        await client.patch(
            BASE + "/not-a-uuid", headers=env["headers"], json={"status": "disabled"}
        )
    ).status_code == 422


async def test_concurrent_duplicate_creation_keeps_original(
    admin_env: dict[str, Any],
) -> None:
    env = admin_env

    async def attempt(password: str) -> Any:
        return await env["client"].post(
            BASE,
            headers=env["headers"],
            json={
                "username": "duplicate",
                "display_name": "Duplicate",
                "role": "user",
                "initial_password": password,
            },
        )

    results = await asyncio.gather(attempt(PASSWORD), attempt(CHANGED))
    assert sorted(r.status_code for r in results) == [201, 409]
    winner = next(r.json() for r in results if r.status_code == 201)
    await login(env, "duplicate", winner["initial_password"])
    async with env["factory"].begin() as db:
        assert (
            await db.scalar(
                select(func.count())
                .select_from(User)
                .where(User.username == "duplicate")
            )
            == 1
        )
        assert (
            await db.scalar(
                select(func.count())
                .select_from(AuditLog)
                .where(AuditLog.action == "admin.user.create")
            )
            == 1
        )


@pytest.mark.parametrize("field,value", [("status", "disabled"), ("role", "user")])
async def test_mutual_admin_operations_serialize_without_deadlock(
    admin_env: dict[str, Any], field: str, value: str
) -> None:
    env, client = admin_env, admin_env["client"]
    second = await create(env, "second-admin", role="admin")
    token = await login(env, "second-admin", second["initial_password"])
    await change(env, token, second["initial_password"], CHANGED)
    responses = await asyncio.wait_for(
        asyncio.gather(
            client.patch(
                BASE + "/" + second["id"], headers=env["headers"], json={field: value}
            ),
            client.patch(
                BASE + "/" + str(env["owner"]),
                headers=header(token),
                json={field: value},
            ),
        ),
        timeout=10,
    )
    assert sorted(r.status_code for r in responses) == [200, 401]
    async with env["factory"].begin() as db:
        assert (
            await db.scalar(
                select(func.count())
                .select_from(User)
                .where(User.role == "admin", User.status == "active")
            )
            == 1
        )


async def test_admin_can_reset_self_and_must_reauthenticate(
    admin_env: dict[str, Any],
) -> None:
    env, client = admin_env, admin_env["client"]
    response = await client.post(
        BASE + "/" + str(env["owner"]) + "/reset-password", headers=env["headers"]
    )
    assert response.status_code == 200
    assert (await client.get(BASE, headers=env["headers"])).status_code == 401
    token = await login(env, env["username"], response.json()["initial_password"])
    assert (await client.get(BASE, headers=header(token))).json()[
        "code"
    ] == "MUST_CHANGE_PASSWORD"
    await change(env, token, response.json()["initial_password"], ADMIN_PASSWORD)
    assert (await client.get(BASE, headers=header(token))).status_code == 200


@pytest.mark.parametrize("operation", ["disable", "reset"])
async def test_failed_audit_rolls_back_account_and_session_changes(
    admin_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    from app.services.sessions import Sessions

    env, client = admin_env, admin_env["client"]
    user = await create(env, "rollback-member", initial_password=PASSWORD)
    token = await login(env, "rollback-member", PASSWORD)
    await change(env, token, PASSWORD, CHANGED)

    def fail_audit(self: Sessions, action: str, *args: Any, **kwargs: Any) -> None:
        raise RuntimeError("hidden-secret")

    with monkeypatch.context() as scoped:
        scoped.setattr(Sessions, "audit", fail_audit)
        url = BASE + "/" + user["id"]
        response = (
            await client.patch(url, headers=env["headers"], json={"status": "disabled"})
            if operation == "disable"
            else await client.post(url + "/reset-password", headers=env["headers"])
        )
    assert response.status_code == 500 and "hidden-secret" not in response.text
    assert (await client.get("/api/auth/me", headers=header(token))).status_code == 200
    # A failed reset must preserve the prior password and must-change flag too.
    token = await login(env, "rollback-member", CHANGED)
    assert token["user"]["must_change_password"] is False
    async with env["factory"].begin() as db:
        row = await db.scalar(select(User).where(User.username == "rollback-member"))
        assert row.status == "active"
        assert (
            await db.scalar(
                select(func.count())
                .select_from(AuditLog)
                .where(
                    AuditLog.action.in_(
                        ["admin.user.update", "admin.user.reset_password"]
                    )
                )
            )
            == 0
        )
