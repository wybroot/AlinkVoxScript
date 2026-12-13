import asyncio
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models import AuditLog, TranscriptVersion
from tests.test_jobs import jobs_env as jobs_env  # noqa: F401
from tests.test_transcription_pipeline import create, run
from tests.test_transcription_pipeline import pipeline as pipeline  # noqa: F401

pytestmark = pytest.mark.integration


@pytest.fixture
async def draft(pipeline):
    env = pipeline
    jid, tid = await create(env)
    base = f"/api/transcripts/{tid}"
    c = env["client"]
    c.headers.update(env["headers"])
    assert (await c.get(base + "/versions")).status_code == 409
    await run(env, jid)
    rows = (await c.get(base + "/segments")).json()["items"]
    return c, base, rows


async def test_restore_racing_editor_preserves_winner(draft):
    c, base, rows = draft
    versions = base + "/versions"
    assert (await c.post(versions, params={"base_version": 1})).status_code == 200
    params = {"base_version": 2}
    edit, restore = await asyncio.gather(
        c.put(
            base + "/segments",
            json={**params, "changes": [{"id": rows[0]["id"], "text": "新稿"}]},
        ),
        c.post(versions + "/1/restore", params=params),
    )
    assert sorted([edit.status_code, restore.status_code]) == [200, 409]
    loser = edit if edit.status_code == 409 else restore
    assert loser.json()["code"] == "VERSION_CONFLICT"
    assert (await c.post(versions, params=params)).status_code == 409
    assert (await c.post(versions + "/1/restore", params=params)).status_code == 409
    assert (
        await c.post(versions + "/1/restore", params={"base_version": 0})
    ).status_code == 422
    assert (await c.get(base)).json()["current_version"] == 3
    expected = "新稿" if edit.status_code == 200 else rows[0]["text"]
    assert (await c.get(base + "/segments")).json()["items"][0]["text"] == expected
    assert len((await c.get(versions)).json()) == 2


async def test_edit_lock_unlock_restore(draft, pipeline):
    c, base, rows = draft
    versions = base + "/versions"
    segments = base + "/segments"
    batch = {
        "base_version": 1,
        "changes": [
            {
                "id": rows[0]["id"],
                "text": "第一段修改",
                "speaker_label": "Alice",
                "start_ms": 5,
            },
            {"id": rows[1]["id"], "speaker_label": "Alice"},
        ],
    }
    result = await c.put(segments, json=batch)
    assert result.json() == {"version_no": 2}, result.text
    assert (await c.put(segments, json=batch)).status_code == 409
    original = (await c.get(versions + "/1")).json()["snapshot"]
    assert set(original) == {"speakers", "segments", "locked"}
    assert original["segments"][0]["text"] == rows[0]["text"]
    assert (await c.post(versions + "/1/lock")).status_code == 409
    assert (await c.post(versions + "/2/lock")).json() == {"version_no": 2}
    assert (await c.get(base)).json()["locked"]
    batch["base_version"] = 2
    assert (await c.put(segments, json=batch)).status_code == 423
    assert (await c.post(versions + "/1/restore")).status_code == 423
    assert (await c.post(versions + "/2/unlock")).json() == {"version_no": 3}
    assert not (await c.get(base)).json()["locked"]
    assert (await c.post(versions + "/1/restore")).json() == {"version_no": 4}
    assert (await c.get(segments)).json()["items"][0]["text"] == rows[0]["text"]
    assert (await c.post(versions + "/2/restore")).json() == {"version_no": 5}
    restored = (await c.get(segments)).json()["items"]
    assert restored[0]["text"] == "第一段修改"
    assert restored[0]["speaker_id"] == restored[1]["speaker_id"] is not None
    assert (await c.get(versions + "/2")).json()["snapshot"]["locked"]
    assert (await c.post(versions)).json() == {"version_no": 6}
    assert (await c.get(versions + "/99")).status_code == 404
    assert [v["version_no"] for v in (await c.get(versions)).json()] == [5, 4, 3, 2, 1]
    async with pipeline["factory"]() as db:
        logs = (
            await db.scalars(
                select(AuditLog).where(AuditLog.action == "transcript.restore")
            )
        ).all()
        assert len(logs) == 2 and logs[0].actor_id == pipeline["owner"] and logs[0].ip


async def test_atomic_conflict_and_retention(draft, pipeline):
    c, base, rows = draft
    url = base + "/segments"
    change = {"id": rows[0]["id"], "text": "新稿"}
    batch = {"base_version": 1, "changes": [change]}
    for invalid in [
        {"id": str(uuid4()), "text": "xx"},
        change,
        {"end_ms": 0},
        {"end_ms": 9999999},
        {"text": "  "},
        {"speaker_label": "  "},
        {"start_ms": None},
    ]:
        bad = {"id": rows[1]["id"], **invalid}
        assert (
            await c.put(url, json={**batch, "changes": [change, bad]})
        ).status_code == 422
    assert not (await c.get(base + "/versions")).json()
    assert (await c.get(url)).json()["items"] == rows
    responses = await asyncio.gather(c.put(url, json=batch), c.put(url, json=batch))
    assert sorted(r.status_code for r in responses) == [200, 409]
    await c.post(base + "/versions/2/lock")
    await c.post(base + "/versions/2/unlock")
    for _ in range(51):
        assert (await c.post(base + "/versions")).status_code == 200
    async with pipeline["factory"]() as db:
        versions = set(await db.scalars(select(TranscriptVersion.version_no)))
        assert len(versions) == 51 and 2 in versions and 1 not in versions


async def test_speaker_permissions_and_restore(draft, pipeline):
    from tests.test_transcripts import login_other

    c, base, rows = draft
    batch = {
        "base_version": 1,
        "changes": [{"id": r["id"], "speaker_label": "speaker_1"} for r in rows],
    }
    assert (await c.put(base + "/segments", json=batch)).status_code == 200
    old = (await c.get(base)).json()["speakers"][0]
    path = base + "/speakers/" + old["id"]
    patch = {"display_name": "周敏", "color": "#ad327e"}
    uid, other = await login_other(pipeline)
    assert (await c.patch(path, headers=other, json=patch)).status_code == 404
    members = base + "/members"
    await c.post(members, json={"user_id": str(uid), "permission": "view"})
    assert (await c.patch(path, headers=other, json=patch)).status_code == 403
    await c.patch(members + "/" + str(uid), json={"permission": "edit"})
    for invalid in [
        {},
        {"color": None},
        {"color": "red"},
        {"display_name": " "},
        {"label": "abc"},
    ]:
        assert (await c.patch(path, json=invalid)).status_code == 422
    assert (
        await c.patch(base + "/speakers/" + str(uuid4()), json=patch)
    ).status_code == 404
    assert (await c.patch(path, headers=other, json=patch)).json() == {"version_no": 3}
    assert (
        await c.patch(path, headers=other, json=patch, params={"base_version": 2})
    ).status_code == 409
    assert (await c.get(base)).json()["speakers"] == [{**old, **patch}]
    await c.post(base + "/versions/3/lock")
    assert (await c.patch(path, json={"display_name": None})).status_code == 423
    await c.post(base + "/versions/3/unlock")
    await c.post(base + "/versions/2/restore")
    restored = (await c.get(base)).json()["speakers"][0]
    assert restored["color"] == old["color"] and restored["display_name"] is None
    assert restored["label"] == old["label"]
