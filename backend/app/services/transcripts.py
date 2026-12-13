"""File transcription creation; persistence precedes queue publication."""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.models import Folder, Job, Transcript
from app.services.asr.registry import build_engine
from app.services.diarization import config_path
from app.services.engines import default_snapshot, encrypt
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
