import asyncio
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.api.auth import CurrentUser, Service
from app.api.configuration import Admin
from app.api.transcripts import SegmentInfo
from app.core.errors import AppError, ErrorCode
from app.models import EngineConfig, Segment, SystemSetting
from app.services.engines import decrypt
from app.services.live.buffer import SAMPLE_RATE
from app.services.live.capture import CaptureManager, CaptureState
from app.services.live.network import SETTING, Source, pull
from app.services.live.pipeline import LivePipeline
from app.services.live.sessions import LiveSessions, get_session

router = APIRouter(prefix="/api/live-sessions", tags=["live"])


def live_service(service: Service) -> LiveSessions:
    return LiveSessions(
        service.db, service.redis, service.settings, ip=service.ip, agent=service.agent
    )


Live = Annotated[LiveSessions, Depends(live_service)]


class CreateLive(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=255, pattern=r"^[^\x00-\x1f\x7f]+$")
    language: str = Field(default="zh", pattern=r"^[a-z]{2,3}$")
    diarize: bool = Field(default=False, strict=True)
    save_audio: bool = Field(default=True, strict=True)
    engine_id: UUID | None = None
    hotwords: list[
        Annotated[str, Field(min_length=1, max_length=32, pattern=r"^[^\x00-\x1f]+$")]
    ] = Field(default_factory=list, max_length=16)
    folder_id: UUID | None = None


class LiveInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    host_id: UUID
    title: str
    status: Literal["idle", "live", "ending", "ended", "failed"]
    engine_id: UUID | None
    language: str
    diarize: bool
    save_audio: bool
    folder_id: UUID | None
    transcript_id: UUID | None
    source_type: str | None
    stream_status: str | None = None
    stream_issue: str | None = None
    capture_connected: bool | None = None
    received_ms: int | None = None
    started_at: datetime | None
    ended_at: datetime | None
    created_at: datetime
    updated_at: datetime


class CaptureToken(BaseModel):
    capture_token: str
    ws_url: str


class StopInfo(BaseModel):
    session_id: UUID
    status: Literal["ending"] = "ending"
    job_id: UUID


class Backlog(BaseModel):
    segments: list[SegmentInfo]
    has_more: bool


@router.get("/defaults")
async def defaults(user: CurrentUser, live: Live) -> dict[str, bool | int]:
    save = await live.db.get(SystemSetting, "live_default_save_audio")
    grace = await live.db.get(SystemSetting, "capture_grace_seconds")
    return {
        "save_audio": save.value if save else True,
        "capture_grace_seconds": grace.value if grace else 30,
    }


class LiveEngine(BaseModel):
    id: UUID
    name: str
    provider: str
    is_default: bool
    cantonese: bool


@router.get("/engines")
async def engines(user: CurrentUser, live: Live) -> list[LiveEngine]:
    rows = await live.db.scalars(
        select(EngineConfig)
        .where(EngineConfig.kind == "asr", EngineConfig.enabled)
        .order_by(EngineConfig.name)
    )
    return [
        LiveEngine(
            id=row.id,
            name=row.name,
            provider=row.provider,
            is_default=row.is_default,
            cantonese=row.provider == "faster_whisper"
            and row.config_preview.get("model") in {"large-v3", "large-v3-turbo"},
        )
        for row in rows
    ]


@router.post("", status_code=201)
async def create(body: CreateLive, user: CurrentUser, live: Live) -> LiveInfo:
    if "save_audio" not in body.model_fields_set:
        body.save_audio = bool((await defaults(user, live))["save_audio"])
    item = await live.create(user.id, **body.model_dump())
    await live.db.commit()
    return LiveInfo.model_validate(item)


@router.post("/{sid}/start")
async def start(
    sid: UUID,
    user: CurrentUser,
    live: Live,
    response: Response,
    request: Request,
    source_type: Literal["browser", "agent"] | None = None,
) -> CaptureToken:
    manager = request.app.state.capture_manager
    if manager is None:
        raise AppError(ErrorCode.LIVE_BACKEND_UNAVAILABLE, "实时服务正在恢复")
    manager.require_ready()
    item, token = await live.start(sid, user.id)
    if source_type:
        item.source_type = source_type
    await live.db.commit()
    response.headers["Cache-Control"] = "no-store"
    return CaptureToken(capture_token=token, ws_url=f"/ws/capture/{sid}")


@router.post("/{sid}/start-stream")
async def start_stream(
    sid: UUID, user: Admin, live: Live, request: Request
) -> LiveInfo:
    manager: CaptureManager | None = request.app.state.capture_manager
    if manager is None:
        raise AppError(ErrorCode.LIVE_BACKEND_UNAVAILABLE, "实时服务正在恢复")
    manager.require_ready()
    setting = await live.db.get(SystemSetting, SETTING)
    if setting is None:
        raise AppError(ErrorCode.CONFIG_CONFLICT, "未配置网络音频源")
    source = Source.model_validate(decrypt(manager.settings, setting.value))
    item, _ = await live.start(sid, user.id)
    item.source_type = "stream"
    item.capture_token_hash = None
    strategy = await live.db.get(SystemSetting, "streaming_strategy")
    agreement = strategy is not None and strategy.value == "local_agreement"
    state = CaptureState(stream_status="connecting")
    if agreement:
        state.segmenter.max_samples = 15 * SAMPLE_RATE
    state.pipeline = LivePipeline(
        manager.engine,
        manager.redis,
        manager.settings,
        item,
        state.pcm,
        state.notify,
        manager.abort,
        agreement=agreement,
    )
    await live.db.commit()
    manager.states[sid] = state
    state.stream_task = asyncio.create_task(pull(manager, sid, state, source))
    result = LiveInfo.model_validate(item)
    result.stream_status = state.stream_status
    return result


@router.post("/{sid}/stop", status_code=202)
async def stop(sid: UUID, user: CurrentUser, live: Live, request: Request) -> StopInfo:
    item, job = await live.stop(sid, user.id)
    await live.db.commit()
    if request.app.state.capture_manager is not None:
        await request.app.state.capture_manager.finish(sid)
    return StopInfo(session_id=item.id, job_id=job.id)


@router.post("/{sid}/rotate-capture-token")
async def rotate(
    sid: UUID,
    user: CurrentUser,
    live: Live,
    response: Response,
    request: Request,
    source_type: Literal["browser", "agent"] | None = None,
) -> CaptureToken:
    token = await live.rotate(sid, user.id, source_type)
    await live.db.commit()
    if request.app.state.capture_manager is not None:
        await request.app.state.capture_manager.invalidate(sid)
    response.headers["Cache-Control"] = "no-store"
    return CaptureToken(capture_token=token, ws_url=f"/ws/capture/{sid}")


@router.get("/{sid}")
async def detail(
    sid: UUID, user: CurrentUser, live: Live, request: Request
) -> LiveInfo:
    result = LiveInfo.model_validate(await get_session(live.db, sid))
    manager = request.app.state.capture_manager
    if result.host_id == user.id and manager and (state := manager.states.get(sid)):
        if result.source_type in ("browser", "agent"):
            result.capture_connected = (
                state.connection is not None and not state.connection.revoked.is_set()
            )
        result.stream_status = state.stream_status
        result.stream_issue = state.stream_issue
        result.received_ms = state.pcm.received_samples * 1000 // SAMPLE_RATE
    return result


@router.get("/{sid}/segments")
async def segments(
    sid: UUID,
    user: CurrentUser,
    live: Live,
    since_seq: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> Backlog:
    session = await get_session(live.db, sid)
    rows = (
        (
            await live.db.scalars(
                select(Segment)
                .where(
                    Segment.transcript_id == session.transcript_id,
                    Segment.seq > since_seq,
                )
                .order_by(Segment.seq)
                .limit(limit + 1)
            )
        ).all()
        if session.transcript_id is not None
        else []
    )
    return Backlog(
        segments=[SegmentInfo.model_validate(s) for s in rows[:limit]],
        has_more=len(rows) > limit,
    )
