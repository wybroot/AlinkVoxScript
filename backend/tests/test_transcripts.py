import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import select

from app.models import (
    File,
    FileReference,
    Folder,
    Job,
    Transcript,
    TranscriptMember,
    UsageRecord,
    User,
)
from app.services.storage.blob import create_stores
from tests.test_jobs import PASSWORD
from tests.test_jobs import jobs_env as jobs_env  # noqa: F401
from tests.test_transcription_pipeline import create, run
from tests.test_transcription_pipeline import pipeline as pipeline  # noqa: F401

pytestmark = pytest.mark.integration


async def test_find_segment_page_by_sequence(pipeline):
    env = pipeline
    jid, tid = await create(env)
    await run(env, jid)
    client, headers = env["client"], env["headers"]
    path = f"/api/transcripts/{tid}/segments"
    rows = (await client.get(path, headers=headers)).json()["items"]
    hit = rows[-1]
    from app.models import Segment

    async with env["factory"].begin() as db:
        hit["text"] = "这是唯一命中的验收内容 Ab%_/.[ Ab%_/.["
        (await db.get(Segment, UUID(hit["id"]))).text = hit["text"]
    listing = await client.get(
        "/api/transcripts", headers=headers, params={"q": hit["text"]}
    )
    assert listing.json()["items"][0]["match_seq"] == hit["seq"]
    page = (
        await client.get(
            path, headers=headers, params={"page_size": 1, "around_seq": hit["seq"]}
        )
    ).json()
    assert page["page"] == len(rows) and page["items"] == [hit]
    assert page["next_start_ms"] is None
    for ms in (0, hit["start_ms"] - 1, hit["start_ms"], hit["end_ms"] + 1):
        index = max(0, sum(row["start_ms"] <= ms for row in rows) - 1)
        result = await client.get(
            path, headers=headers, params={"page_size": 1, "around_ms": ms, "page": 99}
        )
        data = result.json()
        assert data["page"] == index + 1 and data["items"] == [rows[index]]
        assert data["next_start_ms"] == (
            rows[index + 1]["start_ms"] if index + 1 < len(rows) else None
        )
    assert (
        await client.get(path, headers=headers, params={"around_ms": -1})
    ).status_code == 422
    search = f"/api/transcripts/{tid}/matches"
    body = {"q": "ab%_/.[ "}
    result = await client.post(search, headers=headers, json=body)
    assert result.json() == [{"seq": hit["seq"], "count": 2}]
    assert (
        await client.post(search, headers=headers, json={"q": "   "})
    ).status_code == 422
    _, other = await login_other(env)
    assert (await client.post(search, headers=other, json=body)).status_code == 404
    assert (
        await client.get(path, params={"around_ms": 0}, headers=other)
    ).status_code == 404
    assert (
        await client.get(path, params={"around_seq": 1}, headers=other)
    ).status_code == 404


async def test_retry_canceled_transcription_once(pipeline):
    env = pipeline
    client, headers = env["client"], env["headers"]
    jid, tid = await create(env)
    detail = f"/api/transcripts/{tid}"
    retry = f"/api/jobs/{jid}/retry"
    assert (await client.post(retry, headers=headers)).status_code == 409
    await client.post(f"/api/jobs/{jid}/cancel", headers=headers)
    _, other = await login_other(env, role="admin")
    assert (await client.post(retry, headers=other)).status_code == 404
    assert (await client.get(detail, headers=headers)).json()["can_retry"]
    results = await asyncio.gather(
        *(client.post(retry, headers=headers) for _ in range(2))
    )
    assert sorted(r.status_code for r in results) == [202, 409]
    new = next(r.json() for r in results if r.status_code == 202)
    assert new["transcript_id"] == str(tid)
    new_id = UUID(new["job_id"])
    assert env["published"] == [jid, new_id]
    assert (await client.get(detail, headers=headers)).json()["latest_job"][
        "id"
    ] == str(new_id)
    await run(env, new_id)
    async with env["factory"]() as db:
        assert (await db.get(Job, jid)).status == "canceled"
        assert (await db.get(Transcript, tid)).status == "done"
        assert (await db.scalars(select(UsageRecord))).one().kind == "file"


async def test_failed_retry_expired_and_stale_job(pipeline):
    env = pipeline
    client, headers = env["client"], env["headers"]
    jid, tid = await create(env)
    async with env["factory"].begin() as db:
        (await db.get(Job, jid)).status = "failed"
        (await db.get(Transcript, tid)).status = "failed"
    path = f"/api/jobs/{jid}/retry"
    result = await client.post(path, headers=headers)
    assert result.status_code == 202
    latest = result.json()["job_id"]
    await client.post(f"/api/jobs/{latest}/cancel", headers=headers)
    assert (await client.post(path, headers=headers)).status_code == 409
    async with env["factory"].begin() as db:
        ref = await db.scalar(
            select(FileReference).where(FileReference.transcript_id == tid)
        )
        ref.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    assert not (await client.get(f"/api/transcripts/{tid}", headers=headers)).json()[
        "can_retry"
    ]
    assert (
        await client.post(f"/api/jobs/{latest}/retry", headers=headers)
    ).status_code == 410
    assert len(env["published"]) == 2


async def test_owner_delete_releases_only_this_transcript(pipeline):
    env = pipeline
    client, owner = env["client"], env["headers"]
    jid, tid = await create(env)
    url = f"/api/transcripts/{tid}"
    assert (await client.delete(url, headers=owner)).status_code == 409
    await run(env, jid)
    other, second = await create(env)
    await run(env, other)
    uid, editor = await login_other(env)
    async with env["factory"].begin() as db:
        db.add(
            TranscriptMember(
                transcript_id=tid, user_id=uid, permission="edit", added_by=env["owner"]
            )
        )
        folder = Folder(owner_id=env["owner"], name="临时会议")
        db.add(folder)
        await db.flush()
        fid = folder.id
    assert (
        await client.patch(
            url, headers=editor, json={"title": "协作", "folder_id": str(fid)}
        )
    ).status_code == 200
    assert (await client.delete(url, headers=editor)).status_code == 403
    assert (await client.delete(url, headers=owner)).status_code == 204
    assert (await client.delete(url, headers=owner)).status_code == 404
    for suffix in ["", "/segments", "/audio", "/summaries"]:
        assert (await client.get(url + suffix, headers=editor)).status_code == 404
    assert (
        await client.delete(f"/api/folders/{fid}", headers=owner)
    ).status_code == 204
    async with env["factory"]() as db:
        refs = (
            await db.scalars(
                select(FileReference).where(FileReference.transcript_id == tid)
            )
        ).all()
        assert len(refs) == 2 and all(r.released_at for r in refs)
        assert (await db.get(Transcript, tid)).deleted_at
        assert await db.scalar(
            select(File).where(
                File.kind == "upload_original",
                File.status == "ready",
                File.ref_count == 1,
            )
        )
    assert (
        await client.get(
            f"/api/transcripts/{second}/audio?kind=original", headers=owner
        )
    ).status_code == 302


async def test_personal_summary_trigger(pipeline):
    env = pipeline
    client, admin = env["client"], env["headers"]
    _, user = await login_other(env)
    url = "/api/me/summary-preference"
    assert (await client.get(url, headers=user)).json() == {
        "trigger": None,
        "default": "manual",
    }
    assert (await client.put(url, headers=user, json={"trigger": "auto"})).json()[
        "trigger"
    ] == "auto"
    assert (await client.get(url, headers=admin)).json()["trigger"] is None
    assert (
        await client.put(
            url, headers=user, json={"trigger": "auto", "user_id": str(env["owner"])}
        )
    ).status_code == 422
    await client.patch(
        "/api/admin/settings", headers=admin, json={"summary_trigger": "auto"}
    )
    await client.put(url, headers=user, json={"trigger": "manual"})
    assert (await client.get(url, headers=user)).json() == {
        "trigger": "manual",
        "default": "auto",
    }
    assert (await client.put(url, headers=user, json={"trigger": None})).json() == {
        "trigger": None,
        "default": "auto",
    }


async def login_other(env, *, role="user"):
    name = "reader-" + uuid4().hex
    async with env["factory"].begin() as db:
        owner = await db.get(User, env["owner"])
        other = User(
            username=name,
            display_name="Other",
            role=role,
            password_hash=owner.password_hash,
            must_change_password=False,
        )
        db.add(other)
        await db.flush()
        uid = other.id
    token = (
        await env["client"].post(
            "/api/auth/login", json={"username": name, "password": PASSWORD}
        )
    ).json()["access_token"]
    return uid, {"Authorization": "Bearer " + token}


async def test_list_detail_segments_visibility_and_live_revocation(pipeline):
    env = pipeline
    jid, tid = await create(env)
    await run(env, jid)
    uid, headers = await login_other(env, role="admin")
    routes = [
        f"/api/transcripts/{tid}",
        f"/api/transcripts/{tid}/segments",
        f"/api/transcripts/{tid}/audio",
        f"/api/transcripts/{tid}/audio?redirect=false",
    ]
    for route in routes:
        assert (await env["client"].get(route)).status_code == 401
        assert (await env["client"].get(route, headers=headers)).status_code == 404
    assert (await env["client"].get("/api/transcripts", headers=headers)).json()[
        "total"
    ] == 0
    for permission in ("view", "edit"):
        async with env["factory"].begin() as db:
            member = await db.scalar(
                select(TranscriptMember).where(TranscriptMember.transcript_id == tid)
            )
            if member is None:
                db.add(
                    TranscriptMember(
                        transcript_id=tid,
                        user_id=uid,
                        permission=permission,
                        added_by=env["owner"],
                    )
                )
            else:
                member.permission = permission
        data = (await env["client"].get(routes[0], headers=headers)).json()
        assert (
            data["my_permission"] == permission
            and data["latest_job"]["status"] == "done"
        )
        assert "segments" not in data and "engine_snapshot_encrypted" not in str(data)
        assert data["latest_summary"] is None
        assert (await env["client"].get("/api/transcripts", headers=headers)).json()[
            "total"
        ] == 1
        assert (await env["client"].get(routes[1], headers=headers)).json()[
            "total"
        ] == 3
        assert (await env["client"].get(routes[2], headers=headers)).status_code == 302
    async with env["factory"].begin() as db:
        member = await db.scalar(
            select(TranscriptMember).where(TranscriptMember.transcript_id == tid)
        )
        await db.delete(member)
    for route in routes:
        assert (await env["client"].get(route, headers=headers)).status_code == 404
    own = (await env["client"].get(routes[0], headers=env["headers"])).json()
    assert own["my_permission"] == "owner"
    async with env["factory"].begin() as db:
        (await db.get(Transcript, tid)).deleted_at = datetime.now(UTC)
    for route in routes:
        assert (
            await env["client"].get(route, headers=env["headers"])
        ).status_code == 404
    assert (await env["client"].get("/api/transcripts", headers=env["headers"])).json()[
        "total"
    ] == 0
    assert (
        await env["client"].get(
            "/api/transcripts/" + str(uuid4()), headers=env["headers"]
        )
    ).status_code == 404


async def test_pagination_filters_literal_search_and_recursive_folders(pipeline):
    env = pipeline
    jid, tid = await create(env, title="100%_ meeting")
    await run(env, jid)
    uid, _ = await login_other(env)
    async with env["factory"].begin() as db:
        root = Folder(owner_id=env["owner"], name="Root")
        db.add(root)
        await db.flush()
        child = Folder(owner_id=env["owner"], parent_id=root.id, name="Child")
        foreign = Folder(owner_id=uid, name="Private")
        db.add_all([child, foreign])
        await db.flush()
        (await db.get(Transcript, tid)).folder_id = child.id
        db.add(
            Transcript(
                owner_id=env["owner"],
                title="another",
                source_type="upload",
                folder_id=root.id,
                duration_ms=9999,
            )
        )
        db.add(Transcript(owner_id=uid, title="100%_ hidden", source_type="upload"))
        root_id, foreign_id = root.id, foreign.id
    client, h = env["client"], env["headers"]

    async def listing(**params):
        response = await client.get("/api/transcripts", headers=h, params=params)
        assert response.status_code == 200, response.text
        return response.json()

    title_only = await listing(q="%_")
    assert title_only["total"] == 1 and title_only["items"][0]["match_seq"] is None
    past_end = await listing(q="%_", page=2, page_size=1)
    assert past_end["total"] == 1 and past_end["items"] == []
    nested = await listing(q="今天讨论", folder_id=str(root_id))
    assert nested["total"] == 1 and nested["items"][0]["match_seq"] is not None
    assert (await listing(q="今天讨论"))["items"][0]["id"] == str(tid)
    assert (await listing(folder_id=str(root_id)))["total"] == 2
    assert (await listing(folder_id=str(root_id), recursive="false"))["total"] == 1
    assert (
        await client.get(
            "/api/transcripts", headers=h, params={"folder_id": str(foreign_id)}
        )
    ).status_code == 404
    assert (
        await client.get(
            "/api/transcripts", headers=h, params={"folder_id": str(uuid4())}
        )
    ).status_code == 404
    first, second = (
        await listing(page_size=1, sort="duration"),
        await listing(page=2, page_size=1, sort="duration"),
    )
    assert first["total"] == second["total"] == 2
    assert first["items"][0]["id"] != second["items"][0]["id"]
    assert (await listing(page=3, page_size=1))["items"] == []
    await listing(sort="updated_at")
    data = (
        await client.get(
            f"/api/transcripts/{tid}/segments?page_size=2&page=2", headers=h
        )
    ).json()
    assert data["total"] == 3 and [s["seq"] for s in data["items"]] == [3]
    for path in [
        "/api/transcripts?page=0",
        "/api/transcripts?sort=private",
        "/api/transcripts?page_size=101",
        f"/api/transcripts/{tid}/segments?page=0",
        f"/api/transcripts/{tid}/audio?kind=invalid",
    ]:
        assert (await client.get(path, headers=h)).status_code == 422


@pytest.mark.parametrize("backend", ["local", "s3"])
async def test_signed_audio_range_and_independent_reference_expiry(pipeline, backend):
    env = pipeline
    settings = env["settings"].model_copy(
        update={
            "storage_backend": backend,
            "s3_bucket": "playback-test-" + uuid4().hex,
            "s3_public_endpoint": env["settings"].s3_endpoint,
            "public_base_url": "http://test",
        }
    )
    env["settings"], env["stores"] = settings, create_stores(settings)
    env["app"].state.settings, env["app"].state.blob_stores = settings, env["stores"]
    s3 = env["stores"]["s3"]
    if backend == "s3":
        await asyncio.to_thread(s3.client.make_bucket, s3.bucket)
    try:
        jid, tid = await create(env)
        await run(env, jid)
        url = f"/api/transcripts/{tid}/audio"
        response = await env["client"].get(url, headers=env["headers"])
        assert (
            response.status_code == 302
            and response.headers["cache-control"] == "no-store"
        )
        signed = response.headers["location"]
        assert "Bearer" not in signed and "access_token" not in signed
        async with httpx.AsyncClient() as external:
            client = env["client"] if backend == "local" else external
            ranged = await client.get(signed, headers={"Range": "bytes=0-31"})
            assert ranged.status_code == 206 and len(ranged.content) == 32
            assert ranged.headers["content-range"].startswith("bytes 0-31/")
            seeked = await client.get(signed, headers={"Range": "bytes=64-95"})
            assert seeked.status_code == 206 and len(seeked.content) == 32
        data = (
            await env["client"].get(url + "?redirect=false", headers=env["headers"])
        ).json()
        assert data["url"] and datetime.fromisoformat(
            data["expires_at"]
        ) > datetime.now(UTC) + timedelta(minutes=59)
        async with env["factory"].begin() as db:
            refs = (
                await db.scalars(
                    select(FileReference).where(FileReference.transcript_id == tid)
                )
            ).all()
            original = await db.scalar(
                select(FileReference)
                .join(File)
                .where(
                    FileReference.transcript_id == tid, File.kind == "upload_original"
                )
            )
            original.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        assert (
            await env["client"].get(url + "?kind=original", headers=env["headers"])
        ).status_code == 410
        assert (await env["client"].get(url, headers=env["headers"])).status_code == 302
        async with env["factory"].begin() as db:
            refs = (
                await db.scalars(
                    select(FileReference).where(FileReference.transcript_id == tid)
                )
            ).all()
            for ref in refs:
                ref.released_at = datetime.now(UTC)
        assert (await env["client"].get(url, headers=env["headers"])).status_code == 410
    finally:
        if backend == "s3":

            def cleanup():
                for obj in s3.client.list_objects(s3.bucket, recursive=True):
                    s3.client.remove_object(s3.bucket, obj.object_name)
                s3.client.remove_bucket(s3.bucket)

            await asyncio.to_thread(cleanup)
