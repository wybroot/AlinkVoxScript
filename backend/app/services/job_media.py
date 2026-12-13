"""Managed originals -> temporary mono 16kHz WAV for a task's ASR stage."""

import asyncio
import hashlib
import tempfile
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from sqlalchemy import or_, select

from app.core.errors import AppError
from app.models import File, FileReference, Transcript
from app.services.jobs import FatalJobError
from app.services.media import normalized
from app.services.storage.service import StorageService


@asynccontextmanager
async def normalized_original(
    storage: StorageService, owner: UUID, transcript_id: UUID
) -> AsyncIterator[Path]:
    record = await storage.db.scalar(
        select(File)
        .join(FileReference)
        .join(Transcript, Transcript.id == FileReference.transcript_id)
        .where(
            Transcript.id == transcript_id,
            Transcript.owner_id == owner,
            Transcript.deleted_at.is_(None),
            FileReference.owner_id == owner,
            FileReference.released_at.is_(None),
            or_(
                FileReference.expires_at.is_(None),
                FileReference.expires_at > datetime.now(UTC),
                (Transcript.status == "processing")
                & (await storage.policy("original_retention_days") == 0),
            ),
            File.owner_id == owner,
            File.kind == "upload_original",
            File.status == "ready",
        )
        .limit(1)
    )
    if record is None:
        raise FatalJobError("FILE_EXPIRED")
    scratch = storage.settings.storage_dir / "tmp"
    await asyncio.to_thread(scratch.mkdir, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="job-source-", dir=scratch) as directory:
        source = Path(directory) / ("original" + Path(record.object_key).suffix)
        digest, size = hashlib.sha256(), 0
        try:
            with source.open("wb") as output:
                async for chunk in storage.stores[record.storage].get_stream(
                    record.object_key
                ):
                    size += len(chunk)
                    if size > record.size_bytes:
                        raise FatalJobError("MEDIA_DECODE_FAILED")
                    digest.update(chunk)
                    await asyncio.to_thread(output.write, chunk)
            if size != record.size_bytes or digest.hexdigest() != record.sha256:
                raise FatalJobError("MEDIA_DECODE_FAILED")
        except FileNotFoundError:
            raise FatalJobError("FILE_EXPIRED") from None
        async with AsyncExitStack() as stack:
            try:
                wav = await stack.enter_async_context(normalized(source, scratch))
            except AppError:
                raise FatalJobError("MEDIA_DECODE_FAILED") from None
            yield wav
