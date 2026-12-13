import pytest
from sqlalchemy import select

from app.models import Segment, Transcript
from tests.test_jobs import jobs_env as jobs_env  # noqa: F401
from tests.test_transcription_pipeline import create, run
from tests.test_transcription_pipeline import pipeline as pipeline  # noqa: F401
from tests.test_transcripts import login_other

pytestmark = pytest.mark.integration


async def test_folder_tree_move_and_delete(pipeline):
    env = pipeline
    jid, tid = await create(env)
    await run(env, jid)
    _, other = await login_other(env)
    c = env["client"]
    c.headers.update(env["headers"])
    root = "/api/folders"
    record = f"/api/transcripts/{tid}"
    parent = (await c.post(root, json={"name": "项目"})).json()["id"]
    child = (await c.post(root, json={"name": "评审", "parent_id": parent})).json()[
        "id"
    ]
    a, b = root + "/" + parent, root + "/" + child
    assert (await c.get(root)).json()[0]["children"][0]["id"] == child
    assert (await c.patch(a, json={"parent_id": child})).status_code == 422
    assert (await c.patch(b, headers=other, json={"name": "x"})).status_code == 404
    assert (await c.patch(b, json={"name": "讨论"})).json()["name"] == "讨论"
    assert (
        await c.post(root, headers=other, json={"name": "x", "parent_id": parent})
    ).status_code == 404
    assert (
        await c.patch(record, json={"title": "周会", "folder_id": child})
    ).status_code == 200
    for folder in [a, b]:
        response = await c.delete(folder)
        assert (
            response.status_code == 409
            and response.json()["code"] == "FOLDER_NOT_EMPTY"
        )
    for recursive, count in [(True, 1), (False, 0)]:
        result = await c.get(
            "/api/transcripts", params={"folder_id": parent, "recursive": recursive}
        )
        assert result.json()["total"] == count
    assert (await c.patch(b, json={"parent_id": None})).status_code == 200
    assert (await c.patch(record, json={"folder_id": None})).status_code == 200
    assert (await c.delete(a)).status_code == 204
    assert (await c.delete(b)).status_code == 204


async def test_private_tags_filter_and_revoke(pipeline):
    env = pipeline
    jid, tid = await create(env)
    await run(env, jid)
    uid, other = await login_other(env)
    c = env["client"]
    c.headers.update(env["headers"])
    base = "/api/transcripts"
    route = f"{base}/{tid}"
    assign = route + "/tags"
    tags = "/api/tags"
    body = {"name": "待办"}
    tag = (await c.post(tags, json=body)).json()
    key = tag["id"]
    second = (await c.post(tags, json={"name": "紧急"})).json()["id"]
    theirs = (await c.post(tags, headers=other, json=body)).json()["id"]
    assert (await c.post(tags, json=body)).status_code == 409
    assert (await c.patch(tags + "/" + second, json=body)).status_code == 409
    assert (await c.patch(tags + "/" + key, json={"color": "#188755"})).json()[
        "color"
    ] == "#188755"
    assert (await c.get(tags)).json()[0]["name"] == "待办"
    assert (await c.delete(tags + "/" + theirs)).status_code == 404
    assert (await c.put(assign, json={"tag_ids": [key, key]})).json()["tag_ids"] == [
        key
    ]
    assert (await c.put(assign, json={"tag_ids": [theirs]})).status_code == 404
    assert (
        await c.put(assign, headers=other, json={"tag_ids": [theirs]})
    ).status_code == 404
    assert (
        await c.post(
            route + "/members", json={"user_id": str(uid), "permission": "view"}
        )
    ).status_code == 201
    assert not (await c.get(route, headers=other)).json()["tags"]
    assert (
        await c.put(assign, headers=other, json={"tag_ids": [theirs]})
    ).status_code == 200
    for label, count in [(key, 1), (second, 0), (theirs, 0)]:
        result = (await c.get(base, params={"tag": label})).json()
        assert result["total"] == count
        if count:
            assert [t["id"] for t in result["items"][0]["tags"]] == [key]
    assert (await c.put(assign, json={"tag_ids": []})).status_code == 200
    assert (await c.get(route, headers=other)).json()["tags"][0]["id"] == theirs
    assert (await c.delete(tags + "/" + theirs, headers=other)).status_code == 204
    assert not (await c.get(route, headers=other)).json()["tags"]


async def test_chinese_combined_filters(pipeline):
    env = pipeline
    jid, tid = await create(env)
    await run(env, jid)
    c = env["client"]
    c.headers.update(env["headers"])
    folder = (await c.post("/api/folders", json={"name": "会议"})).json()["id"]
    key = (await c.post("/api/tags", json={"name": "讨论"})).json()["id"]
    base = "/api/transcripts"
    assert (
        await c.patch(
            base + "/" + str(tid), json={"folder_id": folder, "title": "产品答疑"}
        )
    ).status_code == 200
    assert (
        await c.put(f"{base}/{tid}/tags", json={"tag_ids": [key]})
    ).status_code == 200
    async with env["factory"].begin() as db:
        row = await db.scalar(
            select(Segment).where(Segment.transcript_id == tid).order_by(Segment.seq)
        )
        row.text = "研发计划/50%_V1"
        db.add(
            Transcript(
                title="研发计划/50%_V1",
                source_type="live",
                owner_id=env["owner"],
                status="done",
            )
        )
    for q, n in [("研发计划", 1), ("产品答疑", 1), ("/50%_v1", 1), ("50%_V2", 0)]:
        result = await c.get(
            base, params={"q": q, "folder_id": folder, "sort": "duration", "tag": key}
        )
        assert result.json()["total"] == n
