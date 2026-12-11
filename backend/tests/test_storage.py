import asyncio
import hashlib
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import Settings, get_settings
from app.core.errors import AppError, ErrorCode
from app.main import create_app
from app.models import (
    AuditLog,
    Base,
    File,
    FileReference,
    SystemSetting,
    Transcript,
    User,
)
from app.services.media import run_media
from app.services.storage.blob import (
    BlobStore,
    LocalBlobStore,
    S3BlobStore,
    create_stores,
)
from app.services.storage.service import StorageService

pytestmark = pytest.mark.integration
DATA = b"audio-payload" * 100
SHA = hashlib.sha256(DATA).hexdigest()


async def chunks(data: bytes = DATA) -> AsyncIterator[bytes]:
    yield data[:100]
    yield data[100:]


@pytest.fixture(params=["local", "s3"])
async def storage(
    request: pytest.FixtureRequest, tmp_path: Path, isolated_database: str
) -> AsyncIterator[dict[str, Any]]:
    settings = get_settings().model_copy(
        update={
            "storage_backend": request.param,
            "database_url": SecretStr(isolated_database),
            "storage_dir": tmp_path,
            "storage_capacity_dir": None,
            "s3_bucket": "test-" + uuid4().hex,
            "s3_public_endpoint": get_settings().s3_endpoint,
            "public_base_url": "http://test",
        }
    )
    stores = create_stores(settings)
    s3 = stores["s3"]
    assert isinstance(s3, S3BlobStore)
    if request.param == "s3":
        await asyncio.to_thread(s3.client.make_bucket, s3.bucket)
    engine = create_async_engine(isolated_database)
    async with engine.begin() as connection:
        await connection.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    owner, other = uuid4(), uuid4()
    async with factory.begin() as session:
        session.add_all(
            [
                User(
                    id=owner,
                    username="owner",
                    display_name="Owner",
                    password_hash="test",
                ),
                User(
                    id=other,
                    username="other",
                    display_name="Other",
                    password_hash="test",
                ),
            ]
        )
    try:
        yield {
            "settings": settings,
            "stores": stores,
            "factory": factory,
            "owner": owner,
            "other": other,
        }
    finally:
        await engine.dispose()
        if request.param == "s3":

            def remove_bucket() -> None:
                for obj in s3.client.list_objects(s3.bucket, recursive=True):
                    s3.client.remove_object(s3.bucket, obj.object_name)
                s3.client.remove_bucket(s3.bucket)

            await asyncio.to_thread(remove_bucket)


def service(env: dict[str, Any], session: AsyncSession) -> StorageService:
    return StorageService(session, env["stores"], env["settings"])


async def upload(
    env: dict[str, Any],
    *,
    owner: UUID | None = None,
    data: bytes = DATA,
    proxy: bool = False,
) -> tuple[UUID, UUID]:
    owner = owner or env["owner"]
    factory = env["factory"]
    async with factory.begin() as db:
        result = await service(env, db).init_upload(
            owner,
            filename="../../audio.mp3",
            size_bytes=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
            content_type="audio/mpeg",
        )
    if proxy:
        async with factory.begin() as db:
            await service(env, db).proxy_upload(
                owner, result["upload_id"], chunks(data)
            )
    else:
        settings = env["settings"]
        transport = (
            httpx.ASGITransport(app=create_app(settings))
            if settings.storage_backend == "local"
            else None
        )
        async with httpx.AsyncClient(transport=transport) as client:
            response = await client.put(
                result["url"], content=data, headers=result["headers"]
            )
            assert response.status_code == 200, response.text
    async with factory.begin() as db:
        file_id = await service(env, db).complete_upload(owner, result["upload_id"])
    return result["upload_id"], file_id


async def test_blob_contract_range_missing_and_key_safety(
    storage: dict[str, Any],
) -> None:
    """U-STOR-01: both drivers implement identical stream/range/delete behavior."""
    store: BlobStore = storage["stores"][storage["settings"].storage_backend]
    key = "exports/test/blob.bin"
    with pytest.raises(FileNotFoundError):
        await store.stat(key)
    await store.put_stream(key, chunks(), content_type="application/octet-stream")
    assert (await store.stat(key)).size_bytes == len(DATA)
    assert b"".join([chunk async for chunk in store.get_stream(key)]) == DATA
    assert (
        b"".join([chunk async for chunk in store.get_stream(key, offset=7, length=12)])
        == DATA[7:19]
    )
    await store.delete(key)
    await store.delete(key)
    with pytest.raises(FileNotFoundError):
        _ = [chunk async for chunk in store.get_stream(key)]
    for bad in [
        "../escape",
        "/etc/passwd",
        "uploads/../secret",
        "uploads//x",
        "uploads/./x",
        "uploads/x\\y",
        "unknown/x",
        "",
    ]:
        with pytest.raises(ValueError):
            await store.stat(bad)
    with pytest.raises(ValueError):
        _ = [part async for part in store.get_stream(key, offset=-1)]


async def test_upload_dedup_binding_idempotence_isolation_and_stats(
    storage: dict[str, Any],
) -> None:
    """U-STOR-02: two logical references, one unique physical original."""
    first, file_id = await upload(storage)
    second, duplicate = await upload(storage, proxy=True)
    assert duplicate == file_id
    _, separate = await upload(storage, owner=storage["other"])
    assert separate != file_id
    async with storage["factory"].begin() as db:
        svc = service(storage, db)
        assert await svc.complete_upload(storage["owner"], first) == file_id
        assert await svc.complete_upload(storage["owner"], second) == file_id
        record = await db.get(File, file_id)
        assert record.ref_count == 2
        assert record.object_key.endswith("/original.mp3")
        assert await svc.used(storage["owner"]) == len(DATA)
        refs = list(
            (
                await db.scalars(
                    select(FileReference).where(FileReference.file_id == file_id)
                )
            ).all()
        )
        assert len(refs) == 2
        assert all(
            timedelta(days=29) < r.expires_at - datetime.now(UTC) <= timedelta(days=30)
            for r in refs
        )
        a, b = (
            Transcript(owner_id=storage["owner"], title="A", source_type="upload"),
            Transcript(owner_id=storage["owner"], title="B", source_type="upload"),
        )
        db.add_all([a, b])
        await db.flush()
        ra = await svc.bind_upload(storage["owner"], file_id, a.id)
        rb = await svc.bind_upload(storage["owner"], file_id, b.id)
        assert ra.id != rb.id
        assert await svc.audio_url(storage["owner"], a.id, kind="original")
        assert await svc.audio_url(storage["owner"], b.id, kind="original")
        with pytest.raises(AppError, match="没有可用") as error:
            await svc.bind_upload(storage["owner"], file_id, b.id)
        assert error.value.code == ErrorCode.FILE_REFERENCE_UNAVAILABLE
        with pytest.raises(AppError) as error:
            await svc.audio_url(storage["other"], a.id, kind="original")
        assert error.value.code == ErrorCode.NOT_FOUND
        stats = await svc.stats()
        assert stats["by_kind"] == [
            {"kind": "upload_original", "size_bytes": 2 * len(DATA), "objects": 2}
        ]
        assert len(stats["top_users"]) == 2


async def test_complete_validation_expiry_and_owner_hiding(
    storage: dict[str, Any],
) -> None:
    """U-STOR-04: bad/missing/truncated/changed bytes never become ready."""
    async with storage["factory"].begin() as db:
        svc = service(storage, db)
        info = await svc.init_upload(
            storage["owner"],
            filename="a.wav",
            size_bytes=len(DATA),
            sha256=SHA,
            content_type="audio/wav",
        )
        for invalid_owner, invalid_id in [
            (storage["other"], info["upload_id"]),
            (storage["owner"], uuid4()),
        ]:
            with pytest.raises(AppError) as error:
                await svc.complete_upload(invalid_owner, invalid_id)
            assert error.value.code == ErrorCode.UPLOAD_NOT_FOUND
        with pytest.raises(AppError) as error:
            await svc.complete_upload(storage["owner"], info["upload_id"])
        assert error.value.code == ErrorCode.UPLOAD_INCOMPLETE
        pending = await db.get(File, info["upload_id"])
        store = storage["stores"][pending.storage]
        for data in [b"short", b"x" * len(DATA)]:
            await store.put_stream(
                pending.object_key, chunks(data), content_type="audio/wav"
            )
            with pytest.raises(AppError) as error:
                await svc.complete_upload(storage["owner"], pending.id)
            assert error.value.code == ErrorCode.UPLOAD_INCOMPLETE
            assert pending.status == "pending"
        with pytest.raises(AppError) as error:
            await svc.proxy_upload(
                storage["owner"], pending.id, chunks(DATA + b"too large")
            )
        assert error.value.code == ErrorCode.FILE_TOO_LARGE
        pending.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        await db.flush()
        with pytest.raises(AppError) as error:
            await svc.complete_upload(storage["owner"], pending.id)
        assert error.value.code == ErrorCode.UPLOAD_INCOMPLETE


async def test_quota_pending_reservations_and_input_validation(
    storage: dict[str, Any],
) -> None:
    """U-STOR-03: init reserves declared bytes; concurrent init cannot overbook."""
    async with storage["factory"].begin() as db:
        svc = service(storage, db)
        db.add(SystemSetting(key="storage_quota_gb", value=len(DATA) / 1024**3))
        await db.flush()
        await svc.init_upload(
            storage["owner"],
            filename="a.mp3",
            size_bytes=len(DATA),
            sha256=SHA,
            content_type="audio/mpeg",
        )
        assert await svc.used(storage["owner"]) == 0
        assert await svc.used(storage["owner"], reservations=True) == len(DATA)
        with pytest.raises(AppError) as error:
            await svc.init_upload(
                storage["owner"],
                filename="a.mp3",
                size_bytes=1,
                sha256=SHA,
                content_type="audio/mpeg",
            )
        assert error.value.code == ErrorCode.STORAGE_QUOTA_EXCEEDED
        for fields, code in [
            ({"filename": "bad.txt"}, ErrorCode.FILE_FORMAT_UNSUPPORTED),
            ({"size_bytes": 0}, ErrorCode.VALIDATION_ERROR),
            ({"sha256": "X" * 64}, ErrorCode.VALIDATION_ERROR),
            ({"content_type": ""}, ErrorCode.VALIDATION_ERROR),
            ({"size_bytes": 3 * 1024**3}, ErrorCode.FILE_TOO_LARGE),
        ]:
            args = {
                "filename": "a.mp3",
                "size_bytes": 1,
                "sha256": SHA,
                "content_type": "audio/mpeg",
                **fields,
            }
            with pytest.raises(AppError) as error:
                await svc.init_upload(storage["owner"], **args)
            assert error.value.code == code


async def test_cleanup_independent_references_and_playback(
    storage: dict[str, Any],
) -> None:
    """U-STOR-06: repeated cleanup never releases a later reference prematurely."""
    first, file_id = await upload(storage)
    second, _ = await upload(storage)
    now = datetime.now(UTC)
    async with storage["factory"].begin() as db:
        svc = service(storage, db)
        a = Transcript(
            owner_id=storage["owner"], title="Text survives", source_type="upload"
        )
        db.add(a)
        await db.flush()
        await svc.bind_upload(storage["owner"], file_id, a.id)
        playback = await svc.register_product(
            storage["owner"],
            kind="playback_audio",
            key=f"playback/{a.id}.m4a",
            stream=chunks(b"playback"),
            mime="audio/mp4",
            transcript_id=a.id,
            duration_ms=5000,
        )
        assert (
            timedelta(days=89)
            < playback.expires_at - now
            <= timedelta(days=90, seconds=1)
        )
        ref_a, ref_b = (
            await db.get(FileReference, first),
            await db.get(FileReference, second),
        )
        ref_a.expires_at = now - timedelta(seconds=1)
        ref_b.expires_at = now + timedelta(days=5)
        original = await db.get(File, file_id)
        original.expires_at = ref_a.expires_at
        await db.flush()
        assert await svc.cleanup(now=now) == 1
        assert await svc.cleanup(now=now) == 0
        assert original.ref_count == 1 and original.status == "ready"
        assert await svc.audio_url(storage["owner"], a.id)
        with pytest.raises(AppError) as error:
            await svc.audio_url(storage["owner"], a.id, kind="original")
        assert error.value.code == ErrorCode.FILE_EXPIRED
        assert await svc.cleanup(now=now + timedelta(days=6)) == 1
        assert original.ref_count == 0 and original.status == "deleted"
        assert playback.status == "ready"
        assert (await db.get(Transcript, a.id)).title == "Text survives"
        assert await db.scalar(select(func.count()).select_from(AuditLog)) == 2
        assert await svc.release(storage["owner"], second) is False
        assert (
            await storage["stores"][playback.storage].stat(playback.object_key)
        ).size_bytes == 8
        assert await svc.cleanup(now=now + timedelta(days=100)) == 1
        assert playback.status == "deleted"


async def test_concurrent_completes(storage: dict[str, Any]) -> None:
    """Different and identical upload IDs serialize without duplicate references."""

    async def pending() -> UUID:
        async with storage["factory"].begin() as db:
            result = await service(storage, db).init_upload(
                storage["owner"],
                filename="a.mp3",
                size_bytes=len(DATA),
                sha256=SHA,
                content_type="audio/mpeg",
            )
        async with storage["factory"].begin() as db:
            await service(storage, db).proxy_upload(
                storage["owner"], result["upload_id"], chunks()
            )
        return result["upload_id"]

    a, b = await pending(), await pending()

    async def complete(upload_id: UUID) -> UUID:
        async with storage["factory"].begin() as db:
            return await service(storage, db).complete_upload(
                storage["owner"], upload_id
            )

    results = await asyncio.gather(complete(a), complete(a), complete(b), complete(b))
    assert len(set(results)) == 1
    async with storage["factory"].begin() as db:
        assert (await db.get(File, results[0])).ref_count == 2
        assert await db.scalar(select(func.count()).select_from(FileReference)) == 2


async def test_signed_urls_range_expiry_and_tamper(storage: dict[str, Any]) -> None:
    """U-STOR-05 / SEC-11: signed paths, methods and expiry are enforced."""
    store = storage["stores"][storage["settings"].storage_backend]
    key = "exports/signed/first.bin"
    other_key = "exports/signed/other.bin"
    await store.put_stream(key, chunks(), content_type="application/octet-stream")
    await store.put_stream(
        other_key, chunks(b"secret"), content_type="application/octet-stream"
    )
    url = await store.presign_get(key)
    if isinstance(store, LocalBlobStore):
        transport = httpx.ASGITransport(app=create_app(storage["settings"]))
        expired = url.replace(
            urlsplit(url).query, f"expires=1&signature={store.signature('GET', key, 1)}"
        )
    else:
        transport = None
        expired = store.signer.presigned_get_object(
            store.bucket,
            key,
            expires=timedelta(seconds=1),
            request_date=datetime.now(UTC) - timedelta(seconds=30),
        )
    async with httpx.AsyncClient(transport=transport) as client:
        response = await client.get(url, headers={"Range": "bytes=7-18"})
        assert response.status_code == 206
        assert response.content == DATA[7:19]
        assert response.headers["content-range"] == f"bytes 7-18/{len(DATA)}"
        assert (
            await client.get(url.replace("first.bin", "other.bin"))
        ).status_code == 403
        assert (await client.put(url, content=b"overwrite")).status_code == 403
        assert (await client.get(expired)).status_code in {401, 403}


async def test_complete_promotes_immutable_original(storage: dict[str, Any]) -> None:
    """An unexpired staging PUT cannot change bytes of an accepted original."""
    upload_id, file_id = await upload(storage)
    async with storage["factory"].begin() as db:
        original = await db.get(File, file_id)
        store = storage["stores"][original.storage]
        incoming = original.object_key.replace("/original.", "/incoming.")
        await store.put_stream(
            incoming, chunks(b"changed after complete"), content_type="audio/mpeg"
        )
        assert (
            b"".join([part async for part in store.get_stream(original.object_key)])
            == DATA
        )
        assert (
            await service(storage, db).complete_upload(storage["owner"], upload_id)
            == file_id
        )


async def test_delete_failure_preserves_reference(
    storage: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    upload_id, file_id = await upload(storage)
    store = storage["stores"][storage["settings"].storage_backend]
    original_delete = store.delete

    async def fail(key: str) -> None:
        raise AppError(ErrorCode.STORAGE_BACKEND_UNAVAILABLE, "unavailable")

    async with storage["factory"].begin() as db:
        monkeypatch.setattr(store, "delete", fail)
        with pytest.raises(AppError) as error:
            await service(storage, db).release(storage["owner"], upload_id)
        assert error.value.code == ErrorCode.STORAGE_BACKEND_UNAVAILABLE
        assert (await db.get(FileReference, upload_id)).released_at is None
        assert (await db.get(File, file_id)).status == "ready"
        monkeypatch.setattr(store, "delete", original_delete)
        assert await service(storage, db).release(storage["owner"], upload_id)


async def test_s3_unavailable_maps_to_retryable_error(settings: Settings) -> None:
    settings = settings.model_copy(update={"s3_endpoint": "http://127.0.0.1:1"})
    store = S3BlobStore(settings)
    for operation in [
        store.stat("uploads/missing"),
        store.delete("uploads/missing"),
        store.put_stream("uploads/missing", chunks(), content_type="audio/mpeg"),
    ]:
        with pytest.raises(AppError) as error:
            await operation
        assert error.value.code == ErrorCode.STORAGE_BACKEND_UNAVAILABLE


async def test_real_original_to_registered_playback(
    storage: dict[str, Any], tmp_path: Path
) -> None:
    """Service integration: original -> ffmpeg -> registered m4a -> HTTP Range."""
    source = tmp_path / "source.wav"
    await run_media(
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:duration=60",
        str(source),
    )
    upload_id, file_id = await upload(storage, data=source.read_bytes())
    async with storage["factory"].begin() as db:
        svc = service(storage, db)
        transcript = Transcript(
            owner_id=storage["owner"], title="One minute", source_type="upload"
        )
        db.add(transcript)
        await db.flush()
        await svc.bind_upload(storage["owner"], file_id, transcript.id)
        product = await svc.build_playback(storage["owner"], transcript.id)
        assert abs(product.duration_ms - 60000) <= 100
        assert product.mime == "audio/mp4" and product.size_bytes > 0
        assert await svc.release(storage["owner"], upload_id)
        url = await svc.audio_url(storage["owner"], transcript.id)
        assert (await db.get(File, file_id)).status == "deleted"
        assert transcript.title == "One minute"
        with pytest.raises(AppError) as error:
            await svc.build_playback(storage["owner"], transcript.id)
        assert error.value.code == ErrorCode.FILE_EXPIRED
    transport = (
        httpx.ASGITransport(app=create_app(storage["settings"]))
        if storage["settings"].storage_backend == "local"
        else None
    )
    async with httpx.AsyncClient(transport=transport) as client:
        response = await client.get(url, headers={"Range": "bytes=0-31"})
        assert response.status_code == 206
        assert b"ftyp" in response.content


async def test_disk_threshold_and_probe_errors(
    storage: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import shutil
    from types import SimpleNamespace

    settings = storage["settings"].model_copy(update={"storage_capacity_dir": tmp_path})
    async with storage["factory"].begin() as db:
        svc = StorageService(db, storage["stores"], settings)
        monkeypatch.setattr(
            shutil, "disk_usage", lambda _: SimpleNamespace(total=100, used=80, free=20)
        )
        assert (await svc.capacity())["warning"] is True
        monkeypatch.setattr(
            shutil, "disk_usage", lambda _: SimpleNamespace(total=100, used=90, free=10)
        )
        with pytest.raises(AppError) as error:
            await svc.init_upload(
                storage["owner"],
                filename="a.mp3",
                size_bytes=len(DATA),
                sha256=SHA,
                content_type="audio/mpeg",
            )
        assert error.value.code == ErrorCode.STORAGE_BACKEND_UNAVAILABLE

        def unavailable(_: Path) -> None:
            raise OSError("not mounted")

        monkeypatch.setattr(shutil, "disk_usage", unavailable)
        with pytest.raises(AppError) as error:
            await svc.capacity()
        assert error.value.code == ErrorCode.STORAGE_BACKEND_UNAVAILABLE


async def test_local_capability_rejects_final_writes_and_hides_missing(
    settings: Settings, tmp_path: Path
) -> None:
    settings = settings.model_copy(
        update={
            "storage_backend": "local",
            "storage_dir": tmp_path,
            "public_base_url": "http://test",
        }
    )
    app = create_app(settings)
    store = app.state.blob_stores["local"]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app)) as client:
        for signature in ["中文", "", "not-a-signature"]:
            assert (
                await client.get(
                    "http://test/api/storage/local/uploads/a",
                    params={"expires": 9999999999, "signature": signature},
                )
            ).status_code == 403
        assert (
            await client.put(
                await store.presign_put("uploads/a/original.mp3"), content=b"bad"
            )
        ).status_code == 403
        assert (
            await client.get(await store.presign_get("exports/missing"))
        ).status_code == 404
        # A signature for a safe key cannot authorize a traversal after URL decoding.
        url = (await store.presign_get("uploads/safe")).replace(
            "uploads/safe", "uploads/%2e%2e/secret"
        )
        assert (await client.get(url)).status_code == 403


async def test_init_rejects_unavailable_backend(storage: dict[str, Any]) -> None:
    settings = storage["settings"].model_copy(
        update={"storage_backend": "s3", "s3_endpoint": "http://127.0.0.1:1"}
    )
    stores = create_stores(settings)
    async with storage["factory"].begin() as db:
        with pytest.raises(AppError) as error:
            await StorageService(db, stores, settings).init_upload(
                storage["owner"],
                filename="a.wav",
                size_bytes=len(DATA),
                sha256=SHA,
                content_type="audio/wav",
            )
        assert error.value.code == ErrorCode.STORAGE_BACKEND_UNAVAILABLE
        assert await db.scalar(select(func.count()).select_from(File)) == 0


async def test_manual_storage_commands(
    storage: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from app.services.storage import cli, initialize

    monkeypatch.setattr(cli, "get_settings", lambda: storage["settings"])
    await cli.execute("stats")
    result = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert result["by_kind"] == [] and result["top_users"] == []
    assert result["quota_bytes"] == 10 * 1024**3
    await cli.execute("cleanup")
    result = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert result == {"released_references": 0, "scratch_removed": 0}
    if storage["settings"].storage_backend == "s3":
        monkeypatch.setattr(initialize, "get_settings", lambda: storage["settings"])
        store = storage["stores"]["s3"]
        await asyncio.to_thread(store.client.remove_bucket, store.bucket)
        await initialize.initialize()
        await initialize.initialize()
        assert await asyncio.to_thread(store.client.bucket_exists, store.bucket)
