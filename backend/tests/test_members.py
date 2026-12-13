from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models import AuditLog, User
from tests.test_jobs import jobs_env as jobs_env  # noqa: F401
from tests.test_transcription_pipeline import create, run
from tests.test_transcription_pipeline import pipeline as pipeline  # noqa: F401
from tests.test_transcripts import login_other


@pytest.mark.integration
async def test_permission_lifecycle(pipeline):
    env = pipeline
    jid, tid = await create(env)
    await run(env, jid)
    c, owner = env["client"], env["headers"]
    uid, other = await login_other(env, role="admin")
    async with env["factory"]() as db:
        name = (await db.get(User, uid)).username
    base = f"/api/transcripts/{tid}"
    members = base + "/members"
    target = members + "/" + str(uid)
    versions = base + "/versions"
    candidate = {"user_id": str(uid), "permission": "view"}
    rows = (await c.get(base + "/segments", headers=owner)).json()["items"]
    batch = {"base_version": 1, "changes": [{"id": rows[0]["id"], "text": "协作稿"}]}
    assert (await c.get(members)).status_code == 401
    for path in [members, versions]:
        assert (await c.get(path, headers=other)).status_code == 404
    assert (
        await c.get(members + "/lookup", params={"username": name}, headers=owner)
    ).json()["user_id"] == str(uid)
    assert (
        await c.get(members + "/lookup?username=unknown", headers=owner)
    ).status_code == 404
    assert (
        await c.post(
            members, headers=owner, json={**candidate, "user_id": str(env["owner"])}
        )
    ).status_code == 422
    assert (
        await c.post(
            members, headers=owner, json={**candidate, "user_id": str(uuid4())}
        )
    ).status_code == 404
    assert (await c.post(members, headers=owner, json=candidate)).status_code == 201
    assert (await c.post(members, headers=owner, json=candidate)).status_code == 422
    assert (await c.get(members, headers=owner)).json()[0]["username"] == name
    assert (await c.get(versions, headers=other)).status_code == 200
    assert (
        await c.put(base + "/segments", headers=other, json=batch)
    ).status_code == 403
    for path in [
        versions,
        versions + "/1/lock",
        versions + "/1/unlock",
        versions + "/1/restore",
    ]:
        assert (await c.post(path, headers=other)).status_code == 403
    assert (
        await c.patch(target, headers=owner, json={"permission": "edit"})
    ).status_code == 200
    assert (await c.get(members, headers=other)).status_code == 403
    assert (await c.delete(target, headers=other)).status_code == 403
    assert (await c.put(base + "/segments", headers=other, json=batch)).json() == {
        "version_no": 2
    }
    for op in ["2/lock", "2/unlock", "1/restore"]:
        assert (await c.post(versions + "/" + op, headers=other)).status_code == 200
    assert (await c.delete(target, headers=owner)).status_code == 204
    assert (await c.delete(target, headers=owner)).status_code == 404
    for path in [base, base + "/segments", base + "/audio", versions + "/1"]:
        assert (await c.get(path, headers=other)).status_code == 404
    async with env["factory"]() as db:
        logs = list(
            await db.scalars(
                select(AuditLog)
                .where(AuditLog.action == "transcript.share")
                .order_by(AuditLog.created_at)
            )
        )
        assert [r.detail["action"] for r in logs] == ["add", "change", "remove"]
        assert all(r.actor_id == env["owner"] and r.ip for r in logs)
