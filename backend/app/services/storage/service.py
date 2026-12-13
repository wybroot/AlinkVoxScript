import asyncio
import hashlib
import shutil
import tempfile
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import IO, Any
from uuid import UUID, uuid4

import structlog
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.models import (
    AuditLog,
    File,
    FileReference,
    Job,
    LiveSession,
    SystemSetting,
    Transcript,
    User,
)
from app.services.media import playback
from app.services.storage.blob import CHUNK, BlobStore

DEFAULTS: dict[str, Any] = {
    "storage_quota_gb": 10,
    "original_retention_days": 30,
    "playback_retention_days": 90,
    "export_retention_days": 7,
    "upload_mode": "direct",
    "max_upload_mb": 2048,
    "file_max_hours": None,
}
EXTENSIONS = {"mp3", "wav", "m4a", "aac", "flac", "ogg", "mp4", "mov", "mkv", "avi"}


async def file_chunks(source: IO[bytes]) -> AsyncIterator[bytes]:
    await asyncio.to_thread(source.seek, 0)
    while chunk := await asyncio.to_thread(source.read, CHUNK):
        yield chunk


class StorageService:
    """Caller owns the transaction. All mutations serialize on the owner row.

    No irreversible removal of ready objects happens until their last reference
    is released. Staging bytes remain registered for retry-safe deferred cleanup.
    """

    def __init__(
        self, session: AsyncSession, stores: dict[str, BlobStore], settings: Settings
    ) -> None:
        self.db = session
        self.stores = stores
        self.settings = settings

    async def policy(self, key: str) -> Any:
        row = await self.db.get(SystemSetting, key)
        return row.value if row else DEFAULTS[key]

    async def lock_owner(self, owner: UUID) -> None:
        found = await self.db.scalar(
            select(User.id).where(User.id == owner).with_for_update()
        )
        if found is None:
            raise AppError(ErrorCode.NOT_FOUND, "用户不存在")

    async def used(self, owner: UUID, *, reservations: bool = False) -> int:
        condition = File.status == "ready"
        if reservations:
            condition = or_(
                condition,
                (File.status == "pending") & (File.expires_at > datetime.now(UTC)),
            )
        return int(
            await self.db.scalar(
                select(func.coalesce(func.sum(File.size_bytes), 0)).where(
                    File.owner_id == owner, condition
                )
            )
            or 0
        )

    async def capacity(self) -> dict[str, Any]:
        root = self.settings.storage_capacity_dir
        if root is None and self.settings.storage_backend == "local":
            root = self.settings.storage_dir
            await asyncio.to_thread(root.mkdir, parents=True, exist_ok=True)
        if root is None:
            return {
                "total_bytes": None,
                "free_bytes": None,
                "used_percent": None,
                "warning": False,
            }
        try:
            disk = await asyncio.to_thread(shutil.disk_usage, root)
        except OSError:
            raise AppError(
                ErrorCode.STORAGE_BACKEND_UNAVAILABLE, "存储容量探测失败"
            ) from None
        percent = disk.used / disk.total * 100
        if percent >= 80:
            structlog.get_logger().warning("storage.disk_high", used_percent=percent)
        return {
            "total_bytes": disk.total,
            "free_bytes": disk.free,
            "used_percent": percent,
            "warning": percent >= 80,
        }

    async def upload_limits(self, owner: UUID) -> dict[str, int]:
        ready, pending = (
            await self.db.execute(
                select(
                    func.sum(File.size_bytes).filter(File.status == "ready"),
                    func.sum(File.size_bytes).filter(
                        File.status == "pending", File.expires_at > datetime.now(UTC)
                    ),
                ).where(File.owner_id == owner)
            )
        ).one()
        return {
            "used_bytes": int(ready or 0),
            "reserved_bytes": int(pending or 0),
            "quota_bytes": int(float(await self.policy("storage_quota_gb")) * 1024**3),
            "max_file_bytes": int(await self.policy("max_upload_mb")) * 1024**2,
        }

    async def ensure_quota(
        self, owner: UUID, extra: int, *, reservations: bool = True
    ) -> None:
        quota = int(float(await self.policy("storage_quota_gb")) * 1024**3)
        if await self.used(owner, reservations=reservations) + extra > quota:
            raise AppError(ErrorCode.STORAGE_QUOTA_EXCEEDED, "存储配额不足")

    async def init_upload(
        self,
        owner: UUID,
        *,
        filename: str,
        size_bytes: int,
        sha256: str,
        content_type: str,
    ) -> dict[str, Any]:
        ext = Path(filename).suffix.lower().lstrip(".")
        if ext not in EXTENSIONS:
            raise AppError(ErrorCode.FILE_FORMAT_UNSUPPORTED, "不支持的文件格式")
        if (
            size_bytes <= 0
            or len(sha256) != 64
            or any(c not in "0123456789abcdef" for c in sha256)
        ):
            raise AppError(ErrorCode.VALIDATION_ERROR, "文件大小或 SHA-256 无效")
        if not content_type or len(content_type) > 128:
            raise AppError(ErrorCode.VALIDATION_ERROR, "Content-Type 无效")
        if size_bytes > int(await self.policy("max_upload_mb")) * 1024**2:
            raise AppError(ErrorCode.FILE_TOO_LARGE, "文件超过上传上限")
        await self.lock_owner(owner)
        await self.ensure_quota(owner, size_bytes)
        capacity = await self.capacity()
        if capacity["used_percent"] is not None and capacity["used_percent"] >= 90:
            raise AppError(
                ErrorCode.STORAGE_BACKEND_UNAVAILABLE, "存储空间不足，暂不接受新上传"
            )
        now = datetime.now(UTC)
        upload_id = uuid4()
        key = f"uploads/{now:%Y/%m}/{upload_id}/incoming.{ext}"
        # A missing random key confirms backend reachability. Presigning alone
        # is an offline operation and would otherwise hide a MinIO outage.
        try:
            await self.stores[self.settings.storage_backend].stat(key)
        except FileNotFoundError:
            pass
        else:
            raise AppError(ErrorCode.VERSION_CONFLICT, "上传对象键已存在")
        expires = now + timedelta(seconds=self.settings.presign_put_ttl_seconds)
        mode = await self.policy("upload_mode")
        url = (
            f"{self.settings.public_base_url.rstrip('/')}/api/uploads/{upload_id}/content"
            if mode == "proxy"
            else await self.stores[self.settings.storage_backend].presign_put(
                key, ttl=self.settings.presign_put_ttl_seconds
            )
        )
        self.db.add(
            File(
                id=upload_id,
                owner_id=owner,
                kind="upload_original",
                storage=self.settings.storage_backend,
                object_key=key,
                mime=content_type,
                size_bytes=size_bytes,
                sha256=sha256,
                status="pending",
                ref_count=0,
                expires_at=expires,
            )
        )
        await self.db.flush()
        return {
            "upload_id": upload_id,
            "url": url,
            "method": "PUT",
            "headers": {"Content-Type": content_type},
            "expires_at": expires,
        }

    async def pending(self, owner: UUID, upload_id: UUID) -> File:
        record = await self.db.get(File, upload_id, populate_existing=True)
        if record is None or record.owner_id != owner:
            raise AppError(ErrorCode.UPLOAD_NOT_FOUND, "上传不存在")
        if (
            record.status != "pending"
            or record.expires_at is None
            or record.expires_at <= datetime.now(UTC)
        ):
            raise AppError(ErrorCode.UPLOAD_INCOMPLETE, "上传已结束或超时")
        return record

    async def cancel_upload(self, owner: UUID, upload_id: UUID) -> None:
        await self.lock_owner(owner)
        record = await self.db.get(File, upload_id, populate_existing=True)
        if (
            record is None
            or record.owner_id != owner
            or record.kind != "upload_original"
        ):
            raise AppError(ErrorCode.UPLOAD_NOT_FOUND, "上传不存在")
        if record.status == "deleted" and "/incoming." in record.object_key:
            return
        if record.status != "pending" or "/incoming." not in record.object_key:
            raise AppError(ErrorCode.UPLOAD_INCOMPLETE, "上传已完成，不能取消")
        # Keep the cleanup deadline: issued PUTs remain usable until expiry.
        record.status = "deleted"
        record.deleted_at = record.updated_at = datetime.now(UTC)

    async def proxy_upload(
        self, owner: UUID, upload_id: UUID, stream: AsyncIterator[bytes]
    ) -> None:
        await self.lock_owner(owner)
        record = await self.pending(owner, upload_id)

        async def bounded() -> AsyncIterator[bytes]:
            size = 0
            async for chunk in stream:
                size += len(chunk)
                if size > record.size_bytes:
                    raise AppError(ErrorCode.FILE_TOO_LARGE, "上传超过声明大小")
                yield chunk

        await self.stores[record.storage].put_stream(
            record.object_key,
            bounded(),
            content_type=record.mime or "application/octet-stream",
        )

    async def complete_upload(
        self,
        owner: UUID,
        upload_id: UUID,
        *,
        validate: Callable[[Path], Awaitable[None]] | None = None,
    ) -> UUID:
        await self.lock_owner(owner)
        receipt = await self.db.get(FileReference, upload_id, populate_existing=True)
        if receipt is not None and receipt.owner_id == owner:
            return receipt.file_id
        record = await self.pending(owner, upload_id)
        store = self.stores[record.storage]
        try:
            stat = await store.stat(record.object_key)
            if stat.size_bytes != record.size_bytes:
                raise AppError(ErrorCode.UPLOAD_INCOMPLETE, "文件大小不符")
            # Freeze the bytes we verify; a client may overwrite a staging key
            # using an unexpired PUT URL while complete is running.
            with tempfile.NamedTemporaryFile(
                suffix=Path(record.object_key).suffix
            ) as verified:
                digest = hashlib.sha256()
                size = 0
                async for chunk in store.get_stream(record.object_key):
                    size += len(chunk)
                    if size > record.size_bytes:
                        raise AppError(ErrorCode.UPLOAD_INCOMPLETE, "文件大小不符")
                    digest.update(chunk)
                    await asyncio.to_thread(verified.write, chunk)
                if size != record.size_bytes or digest.hexdigest() != record.sha256:
                    raise AppError(
                        ErrorCode.UPLOAD_INCOMPLETE, "文件大小或 SHA-256 不符"
                    )
                if validate is not None:
                    await asyncio.to_thread(verified.flush)
                    await validate(Path(verified.name))
                existing = await self.db.scalar(
                    select(File).where(
                        File.owner_id == owner,
                        File.kind == "upload_original",
                        File.status == "ready",
                        File.sha256 == record.sha256,
                        File.size_bytes == record.size_bytes,
                    )
                )
                now = datetime.now(UTC)
                days = int(await self.policy("original_retention_days"))
                # Zero-day uploads still need a window to bind the next request.
                expires = now + (
                    timedelta(days=days) if days else timedelta(minutes=15)
                )
                if existing is not None:
                    target = existing
                    record.status, record.deleted_at = "deleted", now
                else:
                    # Keep incoming bytes registered until their capability has
                    # expired, so rollback/retry never loses the upload source.
                    self.db.add(
                        File(
                            owner_id=owner,
                            kind=record.kind,
                            storage=record.storage,
                            object_key=record.object_key,
                            mime=record.mime,
                            size_bytes=record.size_bytes,
                            sha256=record.sha256,
                            status="deleted",
                            ref_count=0,
                            expires_at=record.expires_at,
                            deleted_at=now,
                        )
                    )
                    key = record.object_key.replace("/incoming.", "/original.")
                    await store.put_stream(
                        key,
                        file_chunks(verified.file),
                        content_type=record.mime or "application/octet-stream",
                    )
                    # Free the unique staging key before inserting its tombstone.
                    record.object_key = key
                    record.status = "ready"
                    await self.db.flush([record])
                    target = record
                target.ref_count += 1
                target.expires_at = (
                    min(target.expires_at, expires)
                    if target.expires_at and target is not record
                    else expires
                )
                target.updated_at = now
                record.updated_at = now
                self.db.add(
                    FileReference(
                        id=upload_id,
                        file_id=target.id,
                        owner_id=owner,
                        expires_at=expires,
                    )
                )
                await self.db.flush()
                return target.id
        except FileNotFoundError:
            raise AppError(ErrorCode.UPLOAD_INCOMPLETE, "上传对象尚不存在") from None

    async def bind_upload(
        self, owner: UUID, file_id: UUID, transcript_id: UUID
    ) -> FileReference:
        await self.lock_owner(owner)
        transcript = await self.db.get(Transcript, transcript_id)
        if (
            transcript is None
            or transcript.owner_id != owner
            or transcript.deleted_at is not None
        ):
            raise AppError(ErrorCode.NOT_FOUND, "转写不存在")
        reference = await self.db.scalar(
            select(FileReference)
            .join(File)
            .where(
                File.id == file_id,
                File.owner_id == owner,
                File.kind == "upload_original",
                File.status == "ready",
                FileReference.owner_id == owner,
                FileReference.transcript_id.is_(None),
                FileReference.released_at.is_(None),
                FileReference.expires_at > datetime.now(UTC),
            )
            .order_by(FileReference.created_at, FileReference.id)
            .limit(1)
        )
        if reference is None:
            raise AppError(ErrorCode.FILE_REFERENCE_UNAVAILABLE, "没有可用的上传引用")
        reference.transcript_id = transcript_id
        if await self.policy("original_retention_days") == 0:
            reference.expires_at = datetime.now(UTC)
            target = await self.db.get(File, file_id)
            assert target is not None
            target.expires_at = min(
                target.expires_at or reference.expires_at, reference.expires_at
            )
        await self.db.flush()
        return reference

    async def register_product(
        self,
        owner: UUID,
        *,
        kind: str,
        key: str,
        stream: AsyncIterator[bytes],
        mime: str,
        transcript_id: UUID | None = None,
        live_session_id: UUID | None = None,
        duration_ms: int | None = None,
    ) -> File:
        if kind not in {"playback_audio", "live_recording", "export"}:
            raise ValueError("Unsupported generated product")
        await self.lock_owner(owner)
        if transcript_id is not None:
            transcript = await self.db.get(Transcript, transcript_id)
            if transcript is None or transcript.owner_id != owner:
                raise AppError(ErrorCode.NOT_FOUND, "转写不存在")
        if live_session_id is not None:
            live = await self.db.get(LiveSession, live_session_id)
            if live is None or live.host_id != owner:
                raise AppError(ErrorCode.NOT_FOUND, "会话不存在")
        with tempfile.TemporaryFile() as source:
            size = 0
            digest = hashlib.sha256()
            async for chunk in stream:
                size += len(chunk)
                digest.update(chunk)
                await asyncio.to_thread(source.write, chunk)
            await self.ensure_quota(owner, size)
            # An existing key must never be overwritten by a new generation.
            if await self.db.scalar(
                select(File.id).where(
                    File.storage == self.settings.storage_backend,
                    File.object_key == key,
                )
            ):
                raise AppError(ErrorCode.VERSION_CONFLICT, "产物对象已登记")
            await self.stores[self.settings.storage_backend].put_stream(
                key, file_chunks(source), content_type=mime
            )
        days = int(
            await self.policy(
                "export_retention_days"
                if kind == "export"
                else "playback_retention_days"
            )
        )
        expires = datetime.now(UTC) + timedelta(days=days)
        record = File(
            id=uuid4(),
            owner_id=owner,
            kind=kind,
            storage=self.settings.storage_backend,
            object_key=key,
            mime=mime,
            size_bytes=size,
            sha256=digest.hexdigest(),
            ref_count=1,
            status="ready",
            expires_at=expires,
            duration_ms=duration_ms,
        )
        self.db.add(record)
        await self.db.flush()
        self.db.add(
            FileReference(
                file_id=record.id,
                owner_id=owner,
                transcript_id=transcript_id,
                live_session_id=live_session_id,
                expires_at=expires,
            )
        )
        await self.db.flush()
        return record

    async def audio_url(
        self, owner: UUID, transcript_id: UUID, *, kind: str = "playback"
    ) -> str:
        # M1-8 will perform the full member permission check before calling this.
        # Current storage service authorizes owner access only.
        if kind not in {"original", "playback"}:
            raise AppError(ErrorCode.VALIDATION_ERROR, "未知音频类型")
        transcript = await self.db.get(Transcript, transcript_id)
        if (
            transcript is None
            or transcript.owner_id != owner
            or transcript.deleted_at is not None
        ):
            raise AppError(ErrorCode.NOT_FOUND, "转写不存在")
        kinds = (
            {"upload_original"}
            if kind == "original"
            else {"playback_audio", "live_recording"}
        )
        record = await self.db.scalar(
            select(File)
            .join(FileReference)
            .where(
                FileReference.transcript_id == transcript_id,
                FileReference.owner_id == owner,
                FileReference.released_at.is_(None),
                or_(
                    FileReference.expires_at.is_(None),
                    FileReference.expires_at > datetime.now(UTC),
                ),
                File.status == "ready",
                File.kind.in_(kinds),
            )
        )
        if record is None:
            raise AppError(ErrorCode.FILE_EXPIRED, "音频不存在或已过期")
        return await self.stores[record.storage].presign_get(
            record.object_key, ttl=self.settings.presign_get_ttl_seconds
        )

    async def build_playback(self, owner: UUID, transcript_id: UUID) -> File:
        """Materialize one registered original into a registered AAC playback."""
        await self.lock_owner(owner)
        transcript = await self.db.get(Transcript, transcript_id)
        if (
            transcript is None
            or transcript.owner_id != owner
            or transcript.deleted_at is not None
        ):
            raise AppError(ErrorCode.NOT_FOUND, "转写不存在")
        original = await self.db.scalar(
            select(File)
            .join(FileReference)
            .where(
                File.owner_id == owner,
                File.kind == "upload_original",
                File.status == "ready",
                FileReference.transcript_id == transcript_id,
                FileReference.released_at.is_(None),
                FileReference.expires_at > datetime.now(UTC),
            )
        )
        if original is None:
            raise AppError(ErrorCode.FILE_EXPIRED, "没有可用原件")
        with tempfile.TemporaryDirectory(prefix="vox-playback-") as temporary:
            source, output = (
                Path(temporary) / "source",
                Path(temporary) / "playback.m4a",
            )
            with source.open("wb") as destination:
                async for chunk in self.stores[original.storage].get_stream(
                    original.object_key
                ):
                    await asyncio.to_thread(destination.write, chunk)
            duration_ms = await playback(source, output)
            with output.open("rb") as stream:
                return await self.register_product(
                    owner,
                    kind="playback_audio",
                    key=f"playback/{transcript_id}.m4a",
                    stream=file_chunks(stream),
                    mime="audio/mp4",
                    transcript_id=transcript_id,
                    duration_ms=duration_ms,
                )

    async def release(
        self,
        owner: UUID,
        reference_id: UUID,
        *,
        now: datetime | None = None,
        actor_id: UUID | None = None,
    ) -> bool:
        await self.lock_owner(owner)
        ref = await self.db.get(FileReference, reference_id, populate_existing=True)
        if ref is None or ref.owner_id != owner:
            raise AppError(ErrorCode.NOT_FOUND, "文件引用不存在")
        if ref.released_at is not None:
            return False
        now = now or datetime.now(UTC)
        record = await self.db.get(File, ref.file_id, populate_existing=True)
        assert record is not None
        remaining = list(
            (
                await self.db.scalars(
                    select(FileReference).where(
                        FileReference.file_id == record.id,
                        FileReference.id != ref.id,
                        FileReference.released_at.is_(None),
                    )
                )
            ).all()
        )
        if not remaining:
            # Delete first: failure leaves DB unchanged; a crash after deletion
            # is retried with an idempotent object delete.
            await self.stores[record.storage].delete(record.object_key)
            record.status, record.deleted_at = "deleted", now
        ref.released_at = now
        record.ref_count = len(remaining)
        dates = [r.expires_at for r in remaining if r.expires_at is not None]
        record.expires_at = min(dates) if dates else None
        record.updated_at = now
        self.db.add(
            AuditLog(
                actor_id=actor_id,
                action="storage.cleanup",
                target_type="file",
                target_id=record.id,
                detail={
                    "reference_id": str(ref.id),
                    "owner_id": str(owner),
                    "object_deleted": not remaining,
                },
            )
        )
        await self.db.flush()
        return True

    async def cleanup(
        self, *, now: datetime | None = None, dry_run: bool = False
    ) -> int:
        now = now or datetime.now(UTC)
        # Acquire owner locks in one global order before touching any objects.
        owners = list(
            (
                await self.db.scalars(
                    select(File.owner_id)
                    .where(
                        or_(
                            (File.status == "ready") & (File.expires_at < now),
                            File.status.in_({"pending", "deleted"})
                            & File.object_key.like("%/incoming.%")
                            & (File.expires_at < now - timedelta(hours=24)),
                        ),
                    )
                    .distinct()
                    .order_by(File.owner_id)
                )
            ).all()
        )
        for owner in owners:
            await self.lock_owner(owner)
        references = list(
            (
                await self.db.execute(
                    select(FileReference.owner_id, FileReference.id)
                    .join(File)
                    .where(
                        File.status == "ready",
                        File.expires_at < now,
                        FileReference.released_at.is_(None),
                        FileReference.expires_at < now,
                        ~(
                            (File.kind == "upload_original")
                            & select(Job.id)
                            .where(
                                Job.type == "transcribe",
                                Job.ref_id == FileReference.transcript_id,
                                Job.status.in_(["queued", "running"]),
                            )
                            .exists()
                        ),
                    )
                    .order_by(FileReference.owner_id, FileReference.id)
                    .with_for_update()
                )
            ).all()
        )
        count = 0
        if dry_run:
            return len(references)
        for owner, ref_id in references:
            count += await self.release(owner, ref_id, now=now)
        # Staging objects may be rewritten until their PUT capability expires.
        # Wait an extra 24h; keep tombstones so deletion can always be retried.
        staging = list(
            (
                await self.db.scalars(
                    select(File)
                    .where(
                        File.status.in_({"pending", "deleted"}),
                        File.kind == "upload_original",
                        File.object_key.like("%/incoming.%"),
                        File.expires_at < now - timedelta(hours=24),
                    )
                    .order_by(File.owner_id, File.id)
                )
            ).all()
        )
        for record in staging:
            refreshed = await self.db.get(File, record.id, populate_existing=True)
            assert refreshed is not None
            record = refreshed
            if (
                record.status not in {"pending", "deleted"}
                or "/incoming." not in record.object_key
            ):
                continue
            await self.stores[record.storage].delete(record.object_key)
            record.status, record.deleted_at = "deleted", now
            record.expires_at = None
            record.updated_at = now
        await self.db.flush()
        return count

    async def stats(self) -> dict[str, Any]:
        by_kind = (
            await self.db.execute(
                select(File.kind, func.sum(File.size_bytes), func.count())
                .where(File.status == "ready")
                .group_by(File.kind)
            )
        ).all()
        now = datetime.now(UTC)
        ready = func.coalesce(
            func.sum(File.size_bytes).filter(File.status == "ready"), 0
        )
        pending = func.coalesce(
            func.sum(File.size_bytes).filter(File.status == "pending"), 0
        )
        by_owner = (
            await self.db.execute(
                select(File.owner_id, User.username, ready, pending)
                .join(User, User.id == File.owner_id)
                .where(
                    or_(
                        File.status == "ready",
                        (File.status == "pending") & (File.expires_at > now),
                    )
                )
                .group_by(File.owner_id, User.username)
                .order_by(func.sum(File.size_bytes).desc(), File.owner_id)
                .limit(20)
            )
        ).all()
        day = func.date(func.timezone("UTC", File.created_at))
        trend = await self.db.execute(
            select(day, File.kind, func.sum(File.size_bytes))
            .where(File.status == "ready", day >= now.date() - timedelta(days=6))
            .group_by(day, File.kind)
            .order_by(day.desc(), File.kind)
        )
        return {
            "recent_additions": [
                dict(day=d.isoformat(), kind=k, size_bytes=int(size))
                for d, k, size in trend
            ],
            "by_kind": [
                {"kind": kind, "size_bytes": int(size), "objects": count}
                for kind, size, count in by_kind
            ],
            "top_users": [
                {
                    "owner_id": str(owner),
                    "username": name,
                    "size_bytes": int(size),
                    "reserved_bytes": int(reserved),
                }
                for owner, name, size, reserved in by_owner
            ],
            "quota_bytes": int(float(await self.policy("storage_quota_gb")) * 1024**3),
            "disk": await self.capacity(),
        }
