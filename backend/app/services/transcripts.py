"""File transcription creation; persistence precedes queue publication."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.models import File, FileReference, Folder, Job, Transcript
from app.services.asr.registry import build_engine
from app.services.diarization import config_path
from app.services.engines import default_snapshot, encrypt
from app.services.jobs import Jobs
from app.services.storage.service import StorageService


async def create_transcript(
    db: AsyncSession,
    storage: StorageService,
    settings: Settings,
    owner: UUID,
    *,
    file_id: UUID,
    title: str | None,
    language: str,
    diarize: bool,
    folder_id: UUID | None,
) -> tuple[Transcript, Job]:
    if folder_id is not None:
        folder = await db.get(Folder, folder_id)
        if folder is None or folder.owner_id != owner:
            raise AppError(ErrorCode.NOT_FOUND, "文件夹不存在")
    engine = await default_snapshot(db, settings)
    build_engine(engine.provider, engine.config, settings)
    if diarize:
        config_path(settings)
    transcript = Transcript(
        owner_id=owner,
        folder_id=folder_id,
        title=title or "未命名转写",
        source_type="upload",
        language=language,
        diarize=diarize,
        engine_id=engine.engine_id,
        audio_saved=True,
    )
    db.add(transcript)
    await db.flush()
    await storage.bind_upload(owner, file_id, transcript.id)
    job = Job(
        type="transcribe",
        ref_id=transcript.id,
        engine_snapshot_encrypted=encrypt(settings, engine.model_dump(mode="json")),
    )
    db.add(job)
    await db.flush()
    return transcript, job


async def original_available(db: AsyncSession, transcript: Transcript) -> bool:
    return (
        await db.scalar(
            select(File.id)
            .join(FileReference)
            .where(
                File.owner_id == transcript.owner_id,
                File.kind == "upload_original",
                File.status == "ready",
                FileReference.owner_id == transcript.owner_id,
                FileReference.transcript_id == transcript.id,
                FileReference.released_at.is_(None),
                or_(
                    FileReference.expires_at.is_(None),
                    FileReference.expires_at > datetime.now(UTC),
                ),
            )
            .limit(1)
        )
        is not None
    )


async def retry_transcript(storage: StorageService, owner: UUID, job_id: UUID) -> Job:
    db = storage.db
    await storage.lock_owner(owner)
    old = await Jobs(db).owned(owner, job_id, lock=True)
    if old.type != "transcribe" or old.status not in ("failed", "canceled"):
        raise AppError(ErrorCode.VERSION_CONFLICT, "只能重试已失败或取消的文件转写")
    item = await db.get(Transcript, old.ref_id, with_for_update=True)
    if item is None or item.deleted_at or item.owner_id != owner:
        raise AppError(ErrorCode.NOT_FOUND, "转写不存在")
    latest = await db.scalar(
        select(Job.id)
        .where(Job.type == "transcribe", Job.ref_id == item.id)
        .order_by(Job.created_at.desc(), Job.id)
        .limit(1)
    )
    if item.source_type != "upload" or item.status != "failed" or latest != job_id:
        raise AppError(ErrorCode.VERSION_CONFLICT, "任务状态已变化")
    if not await original_available(db, item):
        raise AppError(ErrorCode.FILE_EXPIRED, "原件已过期，请重新上传")
    engine = await default_snapshot(db, storage.settings)
    if item.diarize:
        config_path(storage.settings)
    item.engine_id = engine.engine_id
    item.status = "queued"
    item.updated_at = datetime.now(UTC)
    job = Job(
        type="transcribe",
        ref_id=item.id,
        requested_by=owner,
        engine_snapshot_encrypted=encrypt(
            storage.settings, engine.model_dump(mode="json")
        ),
    )
    db.add(job)
    await db.flush()
    return job
