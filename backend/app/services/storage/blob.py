import asyncio
import hashlib
import hmac
import os
import tempfile
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from itertools import islice
from pathlib import Path, PurePosixPath
from typing import Protocol
from urllib.parse import quote, urlencode, urlsplit

import urllib3
from minio import Minio
from minio.error import MinioException, S3Error

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode

CHUNK = 256 * 1024
PREFIXES = ("uploads", "playback", "live", "exports")


def validate_key(key: str) -> str:
    path = PurePosixPath(key)
    if (
        not key
        or path.is_absolute()
        or "\\" in key
        or "\x00" in key
        or any(part in {".", "..", ""} for part in key.split("/"))
        or path.parts[0] not in PREFIXES
    ):
        raise ValueError("Invalid object key")
    return key


@dataclass(frozen=True)
class BlobStat:
    size_bytes: int
    content_type: str | None


class BlobStore(Protocol):
    def older_than(self, cutoff: float) -> Iterator[str]: ...
    async def put_stream(
        self, key: str, stream: AsyncIterator[bytes], *, content_type: str
    ) -> None: ...
    def get_stream(
        self, key: str, *, offset: int = 0, length: int = 0
    ) -> AsyncIterator[bytes]: ...
    async def delete(self, key: str) -> None: ...
    async def presign_put(self, key: str, *, ttl: int = 900) -> str: ...
    async def presign_get(self, key: str, *, ttl: int = 3600) -> str: ...
    async def stat(self, key: str) -> BlobStat: ...


@contextmanager
def storage_errors() -> Iterator[None]:
    try:
        yield
    except S3Error as exc:
        if exc.code in {"NoSuchKey", "NoSuchObject"}:
            raise FileNotFoundError("Object not found") from None
        raise AppError(
            ErrorCode.STORAGE_BACKEND_UNAVAILABLE, "对象存储暂不可用"
        ) from None
    except (OSError, MinioException, urllib3.exceptions.HTTPError):
        raise AppError(
            ErrorCode.STORAGE_BACKEND_UNAVAILABLE, "对象存储暂不可用"
        ) from None


async def old_keys(store: BlobStore, cutoff: float) -> AsyncIterator[list[str]]:
    keys = store.older_than(cutoff)
    with storage_errors():
        while batch := await asyncio.to_thread(lambda: list(islice(keys, 500))):
            yield batch


class LocalBlobStore:
    def __init__(self, root: Path, secret: str, base_url: str) -> None:
        self.root = root.resolve()
        self.secret = secret.encode()
        self.base_url = base_url.rstrip("/")

    def older_than(self, cutoff: float) -> Iterator[str]:
        for prefix in PREFIXES:
            folder = self.root / prefix
            if folder.is_symlink():
                continue
            for path in folder.rglob("*"):
                try:
                    if (
                        not path.is_symlink()
                        and path.is_file()
                        and path.stat().st_mtime < cutoff
                    ):
                        yield path.relative_to(self.root).as_posix()
                except FileNotFoundError:
                    continue

    def path(self, key: str) -> Path:
        path = self.root / validate_key(key)
        if not path.resolve().is_relative_to(self.root):
            raise ValueError("Object escapes storage directory")
        return path

    async def put_stream(
        self, key: str, stream: AsyncIterator[bytes], *, content_type: str
    ) -> None:
        path = self.path(key)
        with storage_errors():
            await asyncio.to_thread(path.parent.mkdir, parents=True, exist_ok=True)
            fd, name = await asyncio.to_thread(tempfile.mkstemp, dir=path.parent)
            try:
                with os.fdopen(fd, "wb") as output:
                    async for chunk in stream:
                        await asyncio.to_thread(output.write, chunk)
                    await asyncio.to_thread(output.flush)
                    await asyncio.to_thread(os.fsync, output.fileno())
                await asyncio.to_thread(os.replace, name, path)
            finally:
                await asyncio.to_thread(Path(name).unlink, missing_ok=True)

    async def get_stream(
        self, key: str, *, offset: int = 0, length: int = 0
    ) -> AsyncIterator[bytes]:
        path = self.path(key)
        if offset < 0 or length < 0:
            raise ValueError("Invalid byte range")
        # Open separately so missing objects retain FileNotFoundError semantics.
        if not await asyncio.to_thread(path.is_file):
            raise FileNotFoundError("Object not found")
        with storage_errors(), path.open("rb") as source:
            await asyncio.to_thread(source.seek, offset)
            remaining = length
            while chunk := await asyncio.to_thread(
                source.read, min(CHUNK, remaining) if length else CHUNK
            ):
                yield chunk
                if length:
                    remaining -= len(chunk)
                    if remaining == 0:
                        break

    async def delete(self, key: str) -> None:
        with storage_errors():
            await asyncio.to_thread(self.path(key).unlink, missing_ok=True)

    async def stat(self, key: str) -> BlobStat:
        path = self.path(key)
        if not await asyncio.to_thread(path.is_file):
            raise FileNotFoundError("Object not found")
        with storage_errors():
            return BlobStat((await asyncio.to_thread(path.stat)).st_size, None)

    def signature(self, method: str, key: str, expires: int) -> str:
        payload = f"{method}\n{validate_key(key)}\n{expires}".encode()
        return hmac.new(self.secret, payload, hashlib.sha256).hexdigest()

    def verify(self, method: str, key: str, expires: int, signature: str) -> None:
        if len(signature) != 64 or any(c not in "0123456789abcdef" for c in signature):
            raise AppError(ErrorCode.FORBIDDEN, "文件签名无效或已过期")
        if expires <= time.time() or not hmac.compare_digest(
            self.signature(method, key, expires), signature
        ):
            raise AppError(ErrorCode.FORBIDDEN, "文件签名无效或已过期")

    def _presign(self, method: str, key: str, ttl: int) -> str:
        if not 0 < ttl <= 604800:
            raise ValueError("Invalid signature TTL")
        expires = int(time.time()) + ttl
        query = urlencode(
            {"expires": expires, "signature": self.signature(method, key, expires)}
        )
        return f"{self.base_url}/api/storage/local/{quote(key, safe='/')}?{query}"

    async def presign_put(self, key: str, *, ttl: int = 900) -> str:
        return self._presign("PUT", key, ttl)

    async def presign_get(self, key: str, *, ttl: int = 3600) -> str:
        return self._presign("GET", key, ttl)


class S3BlobStore:
    def __init__(self, settings: Settings) -> None:
        def client(endpoint: str) -> Minio:
            url = urlsplit(endpoint)
            if (
                url.scheme not in {"http", "https"}
                or not url.netloc
                or url.path not in {"", "/"}
            ):
                raise ValueError("S3 endpoint must be an HTTP(S) origin")
            return Minio(
                url.netloc,
                access_key=settings.s3_access_key.get_secret_value(),
                secret_key=settings.s3_secret_key.get_secret_value(),
                secure=url.scheme == "https",
                region="us-east-1",
                http_client=urllib3.PoolManager(
                    timeout=urllib3.Timeout(connect=3, read=30),
                    retries=False,
                ),
            )

        self.client = client(settings.s3_endpoint)
        self.signer = client(settings.s3_public_endpoint)
        self.bucket = settings.s3_bucket

    def older_than(self, cutoff: float) -> Iterator[str]:
        for prefix in PREFIXES:
            for obj in self.client.list_objects(
                self.bucket, prefix=prefix + "/", recursive=True
            ):
                if (
                    obj.object_name
                    and obj.last_modified
                    and obj.last_modified.timestamp() < cutoff
                ):
                    yield obj.object_name

    async def put_stream(
        self, key: str, stream: AsyncIterator[bytes], *, content_type: str
    ) -> None:
        validate_key(key)
        with storage_errors(), tempfile.TemporaryFile() as source:
            size = 0
            async for chunk in stream:
                size += len(chunk)
                await asyncio.to_thread(source.write, chunk)
            await asyncio.to_thread(source.seek, 0)
            await asyncio.to_thread(
                self.client.put_object,
                self.bucket,
                key,
                source,
                size,
                content_type=content_type,
            )

    async def get_stream(
        self, key: str, *, offset: int = 0, length: int = 0
    ) -> AsyncIterator[bytes]:
        validate_key(key)
        if offset < 0 or length < 0:
            raise ValueError("Invalid byte range")
        with storage_errors():
            response = await asyncio.to_thread(
                self.client.get_object, self.bucket, key, offset=offset, length=length
            )
            try:
                while chunk := await asyncio.to_thread(response.read, CHUNK):
                    yield chunk
            finally:
                await asyncio.to_thread(response.close)
                response.release_conn()

    async def delete(self, key: str) -> None:
        validate_key(key)
        with storage_errors():
            await asyncio.to_thread(self.client.remove_object, self.bucket, key)

    async def stat(self, key: str) -> BlobStat:
        validate_key(key)
        with storage_errors():
            result = await asyncio.to_thread(self.client.stat_object, self.bucket, key)
            return BlobStat(result.size or 0, result.content_type)

    async def presign_put(self, key: str, *, ttl: int = 900) -> str:
        validate_key(key)
        with storage_errors():
            return await asyncio.to_thread(
                self.signer.presigned_put_object,
                self.bucket,
                key,
                expires=timedelta(seconds=ttl),
            )

    async def presign_get(self, key: str, *, ttl: int = 3600) -> str:
        validate_key(key)
        with storage_errors():
            return await asyncio.to_thread(
                self.signer.presigned_get_object,
                self.bucket,
                key,
                expires=timedelta(seconds=ttl),
                response_headers={
                    "response-content-disposition": "attachment; filename*=UTF-8''"
                    + quote(key.split("/")[-1])
                }
                if key.startswith("exports/")
                else None,
            )


def create_stores(settings: Settings) -> dict[str, BlobStore]:
    return {
        "local": LocalBlobStore(
            settings.storage_dir,
            settings.secret_key.get_secret_value(),
            settings.public_base_url,
        ),
        "s3": S3BlobStore(settings),
    }
