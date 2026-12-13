import asyncio
import hashlib
import io
import wave
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, ErrorCode
from app.models import File, FileReference, SystemSetting, User
from app.services.media import run_media
from app.services.storage.blob import S3BlobStore, create_stores

pytestmark = pytest.mark.integration
PASSWORD = "upload-test-password-123"
with io.BytesIO() as buffer:
    with wave.open(buffer, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(16000)
        output.writeframes(b"\0\0" * 16000)
    DATA = buffer.getvalue()


def metadata(data: bytes = DATA, **fields: Any) -> dict[str, Any]:
    return {
        "filename": "../../sample.WAV",
        "size_bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "content_type": "audio/wav",
        **fields,
    }


@pytest.fixture(params=["local", "s3"])
async def uploads(
    request: pytest.FixtureRequest, auth_env: dict[str, Any], tmp_path: Path
) -> AsyncIterator[dict[str, Any]]:
    env = auth_env
    settings = env["settings"].model_copy(
        update={
            "storage_backend": request.param,
            "storage_dir": tmp_path,
            "storage_capacity_dir": None,
            "s3_bucket": "upload-test-" + uuid4().hex,
            "s3_public_endpoint": env["settings"].s3_endpoint,
            "public_base_url": "http://test",
        }
    )
    stores = create_stores(settings)
    s3 = stores["s3"]
    assert isinstance(s3, S3BlobStore)
    if request.param == "s3":
        await asyncio.to_thread(s3.client.make_bucket, s3.bucket)
    env["app"].state.settings = settings
    env["app"].state.blob_stores = stores
    env["settings"], env["stores"] = settings, stores
    token = (
        await env["client"].post(
            "/api/auth/login",
            json={"username": env["username"], "password": "test-password-123"},
        )
    ).json()
    env["headers"] = {"Authorization": "Bearer " + token["access_token"]}
    assert (
        await env["client"].post(
            "/api/auth/change-password",
            headers=env["headers"],
            json={"old_password": "test-password-123", "new_password": PASSWORD},
        )
    ).status_code == 204
    async with env["factory"].begin() as db:
        owner = await db.get(User, env["owner"])
        owner.role = "user"  # Uploads must work for ordinary users too.
    try:
        yield env
    finally:
        if request.param == "s3":

            def remove() -> None:
                for obj in s3.client.list_objects(s3.bucket, recursive=True):
                    s3.client.remove_object(s3.bucket, obj.object_name)
                s3.client.remove_bucket(s3.bucket)

            await asyncio.to_thread(remove)


async def policy(env: dict[str, Any], **values: Any) -> None:
    async with env["factory"].begin() as db:
        for key, value in values.items():
            await db.merge(SystemSetting(key=key, value=value))


async def init(
    env: dict[str, Any], data: bytes = DATA, **fields: Any
) -> dict[str, Any]:
    response = await env["client"].post(
        "/api/uploads/init", headers=env["headers"], json=metadata(data, **fields)
    )
    assert response.status_code == 200, response.text
    return response.json()


async def put(
    env: dict[str, Any], receipt: dict[str, Any], data: bytes = DATA
) -> httpx.Response:
    async def stream() -> AsyncIterator[bytes]:
        yield data[:100]
        yield data[100:]

    headers = {**env["headers"], **receipt["headers"]}
    if receipt["url"].startswith("http://test/"):
        return await env["client"].put(
            receipt["url"], headers=headers, content=stream()
        )
    async with httpx.AsyncClient() as client:
        return await client.put(
            receipt["url"], headers=receipt["headers"], content=data
        )


async def complete(env: dict[str, Any], receipt: dict[str, Any]) -> httpx.Response:
    return await env["client"].post(
        "/api/uploads/" + receipt["upload_id"] + "/complete", headers=env["headers"]
    )


async def test_cancel_returns_quota_and_cleans_staging(uploads: dict[str, Any]) -> None:
    from app.services.storage.service import StorageService

    env = uploads
    client, headers = env["client"], env["headers"]
    await policy(env, storage_quota_gb=len(DATA) / 1024**3)
    receipt = await init(env)
    url = "/api/uploads/" + receipt["upload_id"]
    assert (await put(env, receipt)).status_code == 200
    limits = (await client.get("/api/uploads/limits", headers=headers)).json()
    assert limits["reserved_bytes"] == limits["quota_bytes"] == len(DATA)
    assert limits["used_bytes"] == 0
    assert (
        await client.post("/api/uploads/init", headers=headers, json=metadata())
    ).json()["code"] == "STORAGE_QUOTA_EXCEEDED"
    for _ in range(2):
        assert (await client.delete(url, headers=headers)).status_code == 204
    assert (await complete(env, receipt)).status_code == 409
    assert (await client.get("/api/uploads/limits", headers=headers)).json()[
        "reserved_bytes"
    ] == 0
    async with env["factory"].begin() as db:
        storage = StorageService(db, env["stores"], env["settings"])
        record = await db.get(File, UUID(receipt["upload_id"]))
        expires = record.expires_at
        await storage.cleanup(now=expires + timedelta(hours=23))
        store = env["stores"][record.storage]
        assert (await store.stat(record.object_key)).size_bytes == len(DATA)
        await storage.cleanup(now=expires + timedelta(hours=25))
        with pytest.raises(FileNotFoundError):
            await store.stat(record.object_key)
    await init(env)


@pytest.mark.parametrize("mode", ["direct", "proxy"])
async def test_two_stage_validated_upload_and_immutable_original(
    uploads: dict[str, Any], mode: str
) -> None:
    env = uploads
    await policy(env, upload_mode=mode)
    receipt = await init(env)
    assert (
        receipt["method"] == "PUT"
        and "sample" not in receipt["url"]
        and "../" not in receipt["url"]
    )
    expires = datetime.fromisoformat(receipt["expires_at"])
    assert 850 < (expires - datetime.now(UTC)).total_seconds() <= 900
    assert (await put(env, receipt)).status_code == (204 if mode == "proxy" else 200)
    result = await complete(env, receipt)
    assert result.status_code == 200
    file_id = UUID(result.json()["file_id"])
    assert (
        await env["client"].delete(
            "/api/uploads/" + receipt["upload_id"], headers=env["headers"]
        )
    ).status_code == 409
    assert (await complete(env, receipt)).json() == result.json()
    async with env["factory"].begin() as db:
        record = await db.get(File, file_id)
        assert record.status == "ready" and record.ref_count == 1
        assert record.owner_id == env["owner"] and record.object_key.endswith(
            "/original.wav"
        )
        reference = await db.get(FileReference, UUID(receipt["upload_id"]))
        assert reference.file_id == file_id and reference.transcript_id is None
        assert (
            timedelta(days=29)
            < reference.expires_at - datetime.now(UTC)
            <= timedelta(days=30)
        )
        key = record.object_key
    if mode == "direct":
        # An unexpired staging capability can still be replayed, but cannot
        # change the already verified final object or create another reference.
        assert (await put(env, receipt, b"replaced staging bytes")).status_code == 200
        assert (await complete(env, receipt)).json() == result.json()
    store = env["stores"][env["settings"].storage_backend]
    assert b"".join([part async for part in store.get_stream(key)]) == DATA


async def test_format_integrity_and_input_errors(
    uploads: dict[str, Any], tmp_path: Path
) -> None:
    env, client = uploads, uploads["client"]
    response = await client.post(
        "/api/uploads/init", headers=env["headers"], json=metadata(filename="fake.exe")
    )
    assert (
        response.status_code == 415
        and response.json()["code"] == "FILE_FORMAT_UNSUPPORTED"
    )
    for fields in [
        {"sha256": "bad"},
        {"size_bytes": 0},
        {"size_bytes": True},
        {"size_bytes": 2**63},
        {"content_type": "audio/wav\r\nsecret"},
        {"owner_id": str(uuid4())},
    ]:
        assert (
            await client.post(
                "/api/uploads/init", headers=env["headers"], json=metadata(**fields)
            )
        ).status_code == 422
    absent = await init(env)
    assert (await complete(env, absent)).json()["code"] == "UPLOAD_INCOMPLETE"
    for fields in [{"sha256": "0" * 64}, {"size_bytes": len(DATA) + 1}]:
        receipt = await init(env, **fields)
        assert (await put(env, receipt)).status_code == 200
        response = await complete(env, receipt)
        assert (
            response.status_code == 409
            and response.json()["code"] == "UPLOAD_INCOMPLETE"
        )
    video = tmp_path / "video.mp4"
    await run_media(
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=black:s=16x16:d=0.1",
        "-an",
        str(video),
    )
    for data, filename in [
        (b"plain text pretending to be audio", "fake.mp3"),
        (
            b"#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\nhttp://127.0.0.1:1/private\n",
            "fake.mp3",
        ),
        (video.read_bytes(), "video.mp4"),
    ]:
        receipt = await init(env, data, filename=filename)
        assert (await put(env, receipt, data)).status_code == 200
        response = await complete(env, receipt)
        assert (
            response.status_code == 415
            and response.json()["code"] == "FILE_FORMAT_UNSUPPORTED"
        )
    async with env["factory"].begin() as db:
        assert (
            await db.scalar(
                select(func.count()).select_from(File).where(File.status == "ready")
            )
            == 0
        )
        assert await db.scalar(select(func.count()).select_from(FileReference)) == 0


async def test_byte_quota_reservations_duration_and_retry(
    uploads: dict[str, Any],
) -> None:
    env, client = uploads, uploads["client"]
    await policy(env, max_upload_mb=1)
    response = await client.post(
        "/api/uploads/init",
        headers=env["headers"],
        json=metadata(size_bytes=1024**2 + 1),
    )
    assert response.status_code == 413 and response.json()["code"] == "FILE_TOO_LARGE"
    await policy(env, storage_quota_gb=len(DATA) / 1024**3)
    results = await asyncio.gather(
        *(
            client.post("/api/uploads/init", headers=env["headers"], json=metadata())
            for _ in range(2)
        )
    )
    assert sorted(r.status_code for r in results) == [200, 413]
    assert (
        next(r.json() for r in results if r.status_code == 413)["code"]
        == "STORAGE_QUOTA_EXCEEDED"
    )
    receipt = next(r.json() for r in results if r.status_code == 200)
    assert (await put(env, receipt)).status_code == 200
    await policy(env, file_max_hours=0.5 / 3600)
    response = await complete(env, receipt)
    assert response.status_code == 413 and response.json()["code"] == "FILE_TOO_LARGE"
    await policy(env, file_max_hours=None)
    assert (await complete(env, receipt)).status_code == 200
    assert (
        await client.post("/api/uploads/init", headers=env["headers"], json=metadata())
    ).status_code == 413


async def test_authorization_isolation_expiry_and_bounded_proxy(
    uploads: dict[str, Any],
) -> None:
    env, client = uploads, uploads["client"]
    receipt = await init(env)
    base = "/api/uploads/" + receipt["upload_id"]
    for method, url, kwargs in [
        ("POST", "/api/uploads/init", {"json": metadata()}),
        ("PUT", base + "/content", {"content": DATA}),
        ("POST", base + "/complete", {}),
    ]:
        assert (await client.request(method, url, **kwargs)).status_code == 401
    async with env["factory"].begin() as db:
        owner = await db.get(User, env["owner"])
        other = User(
            username="other-" + uuid4().hex,
            display_name="Other",
            password_hash=owner.password_hash,
        )
        db.add(other)
        await db.flush()
        other_id, other_name = other.id, other.username
    token = (
        await client.post(
            "/api/auth/login", json={"username": other_name, "password": PASSWORD}
        )
    ).json()
    headers = {"Authorization": "Bearer " + token["access_token"]}
    assert (
        await client.post("/api/uploads/init", headers=headers, json=metadata())
    ).json()["code"] == "MUST_CHANGE_PASSWORD"
    assert (
        await client.post(
            "/api/auth/change-password",
            headers=headers,
            json={"old_password": PASSWORD, "new_password": PASSWORD + "new"},
        )
    ).status_code == 204
    for method, url in [
        ("DELETE", base),
        ("PUT", base + "/content"),
        ("POST", base + "/complete"),
        ("POST", "/api/uploads/" + str(uuid4()) + "/complete"),
    ]:
        response = await client.request(
            method, url, headers=headers, content=DATA if method == "PUT" else None
        )
        assert (
            response.status_code == 404
            and response.json()["code"] == "UPLOAD_NOT_FOUND"
        )
    # Proxy upload counts actual chunks, without trusting Content-Length.
    response = await client.put(
        base + "/content", headers=env["headers"], content=DATA + b"excess"
    )
    assert response.status_code == 413 and response.json()["code"] == "FILE_TOO_LARGE"
    assert (await complete(env, receipt)).status_code == 409
    assert (
        await client.put(base + "/content", headers=env["headers"], content=DATA)
    ).status_code == 204
    async with env["factory"].begin() as db:
        record = await db.get(File, UUID(receipt["upload_id"]))
        record.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        other = await db.get(User, other_id)
        other.status = "disabled"
    assert (
        await client.post(base + "/complete", headers=env["headers"])
    ).status_code == 409
    assert (
        await client.put(base + "/content", headers=env["headers"], content=DATA)
    ).status_code == 409
    assert (
        await client.post("/api/uploads/init", headers=headers, json=metadata())
    ).json()["code"] == "ACCOUNT_DISABLED"
    assert (
        await client.post("/api/uploads/not-a-uuid/complete", headers=env["headers"])
    ).status_code == 422


async def test_concurrent_dedup_and_failed_commit_retry(
    uploads: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    env = uploads
    first, second = await init(env), await init(env)
    assert (await put(env, first)).status_code == 200
    assert (await put(env, second)).status_code == 200

    async def failed_commit(self: AsyncSession) -> None:
        raise RuntimeError("hidden-db-details")

    with monkeypatch.context() as scoped:
        scoped.setattr(AsyncSession, "commit", failed_commit)
        response = await complete(env, first)
    assert response.status_code == 500 and "hidden-db-details" not in response.text
    async with env["factory"].begin() as db:
        record = await db.get(File, UUID(first["upload_id"]))
        assert record.status == "pending" and record.ref_count == 0
        assert await db.scalar(select(func.count()).select_from(FileReference)) == 0
    results = await asyncio.gather(complete(env, first), complete(env, second))
    assert all(r.status_code == 200 for r in results)
    assert results[0].json() == results[1].json()
    async with env["factory"].begin() as db:
        record = await db.get(File, UUID(results[0].json()["file_id"]))
        assert record.ref_count == 2
        assert await db.scalar(select(func.count()).select_from(FileReference)) == 2


async def test_storage_failure_is_retryable_and_does_not_reserve(
    uploads: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    env = uploads

    async def unavailable(*args: Any, **kwargs: Any) -> None:
        raise AppError(ErrorCode.STORAGE_BACKEND_UNAVAILABLE, "对象存储暂不可用")

    with monkeypatch.context() as scoped:
        scoped.setattr(
            env["stores"][env["settings"].storage_backend], "stat", unavailable
        )
        response = await env["client"].post(
            "/api/uploads/init", headers=env["headers"], json=metadata()
        )
    assert (
        response.status_code == 503
        and response.json()["code"] == "STORAGE_BACKEND_UNAVAILABLE"
    )
    async with env["factory"].begin() as db:
        assert await db.scalar(select(func.count()).select_from(File)) == 0
    assert (await init(env))["upload_id"]
