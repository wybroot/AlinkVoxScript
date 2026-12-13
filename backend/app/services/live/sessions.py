"""Live session transitions; the database is authoritative, Redis is a cache."""

import secrets
from datetime import UTC, datetime
from uuid import UUID

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.models import Folder, Job, LiveSession, Transcript
from app.services.asr.registry import build_engine
from app.services.audit import record
from app.services.diarization import config_path
from app.services.engines import encrypt, selected_snapshot, snapshot
from app.services.live.events import notify_failure
from app.services.sessions import digest

ACTIVE = ("live", "ending")
# All starts serialize across API requests/processes, independent of Redis TTLs.
START_LOCK = 714206


async def transition_lock(db: AsyncSession) -> None:
    await db.execute(select(func.pg_advisory_xact_lock(START_LOCK)))


async def get_session(
    db: AsyncSession, sid: UUID, *, host: UUID | None = None, lock: bool = False
) -> LiveSession:
    query = select(LiveSession).where(
        LiveSession.id == sid,
        ~select(Transcript.id)
        .where(
            Transcript.id == LiveSession.transcript_id,
            Transcript.deleted_at.is_not(None),
        )
        .exists(),
    )
    if lock:
        query = query.with_for_update()
    item = await db.scalar(query.execution_options(populate_existing=True))
    if item is None:
        raise AppError(ErrorCode.NOT_FOUND, "会话不存在")
    if host is not None and item.host_id != host:
        raise AppError(ErrorCode.FORBIDDEN, "仅主持人可以执行此操作")
    return item


async def cache_state(redis: Redis, session: LiveSession) -> None:
    try:
        async with redis.pipeline(transaction=True) as pipe:
            pipe.hset(
                f"live:state:{session.id}",
                mapping={
                    "status": session.status,
                    "started_at": session.started_at.isoformat()
                    if session.started_at
                    else "",
                    "transcript_id": str(session.transcript_id or ""),
                },
            )
            pipe.expire(f"live:state:{session.id}", 43200)
            await pipe.execute()
    except RedisError:
        raise AppError(
            ErrorCode.LIVE_BACKEND_UNAVAILABLE, "实时状态服务暂不可用"
        ) from None


class LiveSessions:
    def __init__(
        self,
        db: AsyncSession,
        redis: Redis,
        settings: Settings,
        *,
        ip: str = "",
        agent: str = "",
    ) -> None:
        self.db, self.redis, self.settings = db, redis, settings
        self.ip, self.agent = ip, agent

    def audit(self, action: str, session: LiveSession) -> None:
        record(
            self.db,
            action,
            actor=session.host_id,
            target_type="live_session",
            target=session.id,
            ip=self.ip,
            agent=self.agent,
        )

    async def create(
        self,
        host: UUID,
        *,
        title: str,
        language: str,
        diarize: bool,
        save_audio: bool,
        engine_id: UUID | None,
        folder_id: UUID | None,
        hotwords: list[str] | None = None,
    ) -> LiveSession:
        if folder_id is not None:
            folder = await self.db.get(Folder, folder_id)
            if folder is None or folder.owner_id != host:
                raise AppError(ErrorCode.NOT_FOUND, "文件夹不存在")
        config = await selected_snapshot(self.db, self.settings, engine_id)
        if language == "yue" and (
            config.provider != "faster_whisper"
            or config.config.get("model", "large-v3")
            not in {"large-v3", "large-v3-turbo"}
        ):
            raise AppError(ErrorCode.VALIDATION_ERROR, "此引擎不支持粤语")
        if hotwords:
            words = tuple(dict.fromkeys(hotwords))
            if config.provider == "funasr":
                merged = {
                    **dict.fromkeys(words, 20),
                    **config.config.get("hotwords", {}),
                }
                config = config.model_copy(
                    update={"config": {**config.config, "hotwords": merged}}
                )
            elif config.provider == "faster_whisper":
                config = config.model_copy(update={"hotwords": words})
            else:
                raise AppError(ErrorCode.VALIDATION_ERROR, "此引擎不支持热词")
        ignored = diarize and not save_audio
        diarize = diarize and save_audio
        build_engine(config.provider, config.config, self.settings)
        if diarize:
            config_path(self.settings)
        item = LiveSession(
            host_id=host,
            title=title,
            language=language,
            diarize=diarize,
            save_audio=save_audio,
            engine_id=config.engine_id,
            engine_snapshot_encrypted=encrypt(
                self.settings, config.model_dump(mode="json")
            ),
            folder_id=folder_id,
        )
        self.db.add(item)
        await self.db.flush()
        self.audit("live.create", item)
        if ignored:
            audit = record(
                self.db,
                "live.diarize_ignored",
                actor=host,
                target_type="live_session",
                target=item.id,
                ip=self.ip,
                agent=self.agent,
            )
            audit.detail = {"reason": "audio_not_saved"}
        return item

    async def start(self, sid: UUID, host: UUID) -> tuple[LiveSession, str]:
        await transition_lock(self.db)
        item = await get_session(self.db, sid, host=host, lock=True)
        if item.status != "idle":
            raise AppError(ErrorCode.SESSION_STATE_INVALID, "会话不能再次开始")
        # v1 supports exactly one active session, including its finalization.
        count = await self.db.scalar(
            select(func.count())
            .select_from(LiveSession)
            .where(LiveSession.status.in_(ACTIVE))
        )
        if count:
            raise AppError(ErrorCode.LIVE_CONCURRENCY_LIMIT, "已有进行中的实时会话")
        config = snapshot(self.settings, item.engine_snapshot_encrypted)
        build_engine(config.provider, config.config, self.settings)
        transcript = Transcript(
            owner_id=host,
            title=item.title,
            source_type="live",
            status="processing",
            language=item.language,
            diarize=item.diarize,
            engine_id=item.engine_id,
            audio_saved=item.save_audio,
            folder_id=item.folder_id,
        )
        self.db.add(transcript)
        await self.db.flush()
        token = secrets.token_urlsafe(32)
        item.transcript_id = transcript.id
        item.status, item.started_at, item.updated_at = (
            "live",
            datetime.now(UTC),
            datetime.now(UTC),
        )
        item.capture_token_hash = digest(token)
        self.audit("live.start", item)
        await self.db.flush()
        await cache_state(self.redis, item)
        return item, token

    async def stop(self, sid: UUID, host: UUID) -> tuple[LiveSession, Job]:
        await transition_lock(self.db)
        item = await get_session(self.db, sid, host=host, lock=True)
        if item.status != "live":
            raise AppError(ErrorCode.SESSION_STATE_INVALID, "会话当前不能停止")
        item.status, item.updated_at = "ending", datetime.now(UTC)
        job = Job(
            type="live_finalize",
            ref_id=item.id,
            priority=9,
            engine_snapshot_encrypted=item.engine_snapshot_encrypted,
        )
        self.db.add(job)
        self.audit("live.stop", item)
        await self.db.flush()
        await cache_state(self.redis, item)
        return item, job

    async def rotate(
        self, sid: UUID, host: UUID, source_type: str | None = None
    ) -> str:
        item = await get_session(self.db, sid, host=host, lock=True)
        if item.status != "live" or item.source_type == "stream":
            raise AppError(ErrorCode.SESSION_STATE_INVALID, "当前会话不能轮换令牌")
        if source_type and item.source_type not in (None, source_type):
            raise AppError(ErrorCode.SESSION_STATE_INVALID, "采集来源不匹配")
        if source_type:
            item.source_type = source_type
        token = secrets.token_urlsafe(32)
        item.capture_token_hash, item.updated_at = digest(token), datetime.now(UTC)
        self.audit("live.capture_token_rotated", item)
        await self.db.flush()
        return token


async def fail_session(db: AsyncSession, redis: Redis, sid: UUID, reason: str) -> bool:
    await transition_lock(db)
    item = await get_session(db, sid, lock=True)
    if item.status not in ACTIVE:
        return False
    item.status, item.ended_at, item.updated_at = (
        "failed",
        datetime.now(UTC),
        datetime.now(UTC),
    )
    item.capture_token_hash = None
    if item.transcript_id is not None:
        transcript = await db.get(Transcript, item.transcript_id)
        if transcript is not None:
            transcript.status, transcript.updated_at = "failed", datetime.now(UTC)
    jobs = (
        await db.scalars(
            select(Job)
            .where(
                Job.type == "live_finalize",
                Job.ref_id == sid,
                Job.status.in_(("queued", "running")),
            )
            .with_for_update()
        )
    ).all()
    for job in jobs:
        job.status, job.error, job.finished_at = "failed", reason, datetime.now(UTC)
        job.updated_at = datetime.now(UTC)
    record(
        db, "live.failed", actor=item.host_id, target_type="live_session", target=sid
    ).detail = {"code": reason}
    await db.flush()
    # A cache failure must not prevent persisting failure/releasing capacity.
    try:
        await cache_state(redis, item)
    except AppError:
        pass
    return True


async def recover_active(engine: AsyncEngine, redis: Redis) -> None:
    async with AsyncSession(engine) as db, db.begin():
        await transition_lock(db)
        active = (
            await db.execute(
                select(LiveSession.id, LiveSession.transcript_id)
                .where(LiveSession.status.in_(ACTIVE))
                .order_by(LiveSession.id)
            )
        ).all()
        for sid, _ in active:
            await fail_session(db, redis, sid, "GATEWAY_RESTARTED")
    for sid, tid in active:
        await notify_failure(redis, sid, tid)
