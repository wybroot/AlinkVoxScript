"""Capture protocol. Never log a URL, subprotocol, device name or PCM payload."""

import asyncio
import hmac
from datetime import UTC, datetime
from time import monotonic
from typing import Literal
from uuid import UUID

import structlog
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, ErrorCode
from app.models import LiveSession, SystemSetting, User
from app.services.live.buffer import MAX_MESSAGE_BYTES, SAMPLE_RATE
from app.services.live.capture import CaptureManager, CaptureRejected
from app.services.live.pipeline import LivePipeline
from app.services.live.sessions import LiveSessions
from app.services.live.vad import VADUnavailable
from app.services.sessions import digest

router = APIRouter()


class CaptureStart(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["start"]
    source_type: Literal["browser", "agent", "stream"]
    device_name: str = Field(max_length=128, pattern=r"^[^\x00-\x1f\x7f]*$")
    sample_rate: Literal[16000] = 16000
    channels: Literal[1] = 1
    format: Literal["s16le"] = "s16le"


class CaptureControl(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["pong", "stop"]


async def authorized(
    db: AsyncSession, sid: UUID, token: str, *, lock: bool = False
) -> LiveSession:
    query = (
        select(LiveSession, User)
        .join(User, User.id == LiveSession.host_id)
        .where(LiveSession.id == sid)
    )
    if lock:
        query = query.with_for_update(read=True, of=(LiveSession, User))
    row = (await db.execute(query)).one_or_none()
    if row is None:
        raise CaptureRejected(4001, "UNAUTHORIZED")
    item: LiveSession = row[0]
    host: User = row[1]
    if item.status not in ("live", "ending"):
        raise CaptureRejected(4010, "SESSION_STATE_INVALID")
    if (
        not item.capture_token_hash
        or not hmac.compare_digest(item.capture_token_hash, digest(token))
        or host.status != "active"
        or host.must_change_password
    ):
        raise CaptureRejected(4001, "UNAUTHORIZED")
    return item


def capture_token(ws: WebSocket) -> str:
    candidates = [
        s for s in ws.scope.get("subprotocols", []) if s.startswith("capture.")
    ]
    if len(candidates) != 1 or not 40 <= len(candidates[0][8:]) <= 128:
        raise CaptureRejected(4001, "UNAUTHORIZED")
    return str(candidates[0][8:])


@router.websocket("/ws/capture/{session_id}")
async def capture(ws: WebSocket, session_id: str) -> None:
    # Accept without echoing the secret subprotocol; then send explicit WS codes.
    await ws.accept(
        subprotocol="pcm.v1" if "pcm.v1" in ws.scope["subprotocols"] else None
    )
    manager: CaptureManager = ws.app.state.capture_manager
    sid: UUID | None = None
    connection = None
    try:
        try:
            sid = UUID(session_id)
        except ValueError:
            raise CaptureRejected(4001, "UNAUTHORIZED") from None
        token = capture_token(ws)
        manager.require_ready()
        async with AsyncSession(manager.engine) as db:
            item = await authorized(db, sid, token)
            status = item.status
            grace = await db.get(SystemSetting, "capture_grace_seconds")
        state, connection = await manager.acquire(sid, ending=status == "ending")
        state.reconnect_grace = grace.value if grace else manager.timings.grace
        await ws.send_json({"type": "state", "status": status, "session_id": str(sid)})
        started = False
        initial_deadline = monotonic() + manager.timings.start
        next_ping = monotonic() + manager.timings.ping
        pong_deadline: float | None = None
        while True:
            if state.retired and not connection.revoked.is_set():
                while connection.events.pending:
                    await ws.send_json(connection.events.pop())
                await ws.close(1000)
                return
            if connection.revoked.is_set():
                raise CaptureRejected(
                    connection.close_code,
                    "SESSION_STATE_INVALID"
                    if connection.close_code == 4010
                    else "UNAUTHORIZED",
                )
            now = monotonic()
            if not started and now >= initial_deadline:
                raise CaptureRejected(4011, "VALIDATION_ERROR")
            if pong_deadline is not None and now >= pong_deadline:
                raise CaptureRejected(1001, "CAPTURE_HEARTBEAT_TIMEOUT")
            if pong_deadline is None and now >= next_ping:
                await ws.send_json({"type": "ping"})
                pong_deadline = now + manager.timings.pong
            async with AsyncSession(manager.engine) as db:
                current = await authorized(db, sid, token)
            if current.status != status:
                status = current.status
                if status == "ending":
                    await manager.ending(sid)
                await ws.send_json(
                    {"type": "state", "status": status, "session_id": str(sid)}
                )
            if connection.events.overflow:
                raise CaptureRejected(1013, "SLOW_CONSUMER")
            while connection.events.pending and not connection.revoked.is_set():
                await ws.send_json(connection.events.pop())
            try:
                message = await asyncio.wait_for(ws.receive(), manager.timings.poll)
                arrived = monotonic()
            except TimeoutError:
                continue
            if message["type"] == "websocket.disconnect":
                return
            data, text = message.get("bytes"), message.get("text")
            if data is not None:
                if not started or len(data) > MAX_MESSAGE_BYTES:
                    raise CaptureRejected(4011, "VALIDATION_ERROR")
                # Shared row locks order ingestion before stop/rotation/disable commits.
                try:
                    async with (
                        state.feed_lock,
                        AsyncSession(manager.engine) as db,
                        db.begin(),
                    ):
                        current = await authorized(db, sid, token, lock=True)
                        if current.status == "live" and not state.retired:
                            if (
                                state.connection is connection
                                and state.ending_deadline is None
                            ):
                                await state.ingest(
                                    data, arrived, save_audio=current.save_audio
                                )
                except OSError:
                    await manager.abort(sid, "LIVE_RECORDING_FAILED")
                    raise CaptureRejected(1011, "LIVE_RECORDING_FAILED") from None
                except VADUnavailable:
                    await manager.abort(sid, "VAD_UNAVAILABLE")
                    raise AppError(
                        ErrorCode.ENGINE_UNAVAILABLE, "语音检测服务暂不可用"
                    ) from None
                continue
            if text is None or len(text.encode()) > 4096:
                raise CaptureRejected(4011, "VALIDATION_ERROR")
            if not started:
                body = CaptureStart.model_validate_json(text)
                async with AsyncSession(manager.engine) as db, db.begin():
                    current = await authorized(db, sid, token, lock=True)
                    if state.pipeline is None and current.status == "live":
                        strategy = await db.get(SystemSetting, "streaming_strategy")
                        agreement = (
                            strategy is not None and strategy.value == "local_agreement"
                        )
                        if agreement:
                            state.segmenter.max_samples = 15 * SAMPLE_RATE
                        state.pipeline = LivePipeline(
                            manager.engine,
                            manager.redis,
                            manager.settings,
                            current,
                            state.pcm,
                            state.notify,
                            manager.abort,
                            agreement=agreement,
                        )
                    if (
                        current.source_type is not None
                        and current.source_type != body.source_type
                    ):
                        raise CaptureRejected(4011, "VALIDATION_ERROR")
                    if current.source_type is None:
                        current.source_type = body.source_type
                        # Do not change ending's stop clock.
                        if current.status == "live":
                            current.updated_at = datetime.now(UTC)
                started = True
            else:
                control = CaptureControl.model_validate_json(text)
                if control.type == "pong":
                    if pong_deadline is not None:
                        pong_deadline = None
                        next_ping = monotonic() + manager.timings.ping
                else:
                    async with AsyncSession(manager.engine) as db, db.begin():
                        current = await authorized(db, sid, token)
                        if current.status == "live":
                            await LiveSessions(
                                db,
                                manager.redis,
                                manager.settings,
                                ip=ws.client.host if ws.client else "",
                                agent=ws.headers.get("user-agent", ""),
                            ).stop(sid, current.host_id)
                    await manager.finish(sid)
    except (CaptureRejected, ValidationError, AppError) as exc:
        if isinstance(exc, CaptureRejected):
            close_code, code = exc.close_code, exc.code
        elif isinstance(exc, ValidationError):
            close_code, code = 4011, "VALIDATION_ERROR"
        else:
            close_code, code = 4010, exc.code.value
        try:
            await ws.send_json(
                {"type": "error", "code": code, "message": "采集连接已关闭"}
            )
            await ws.close(close_code)
        except (WebSocketDisconnect, RuntimeError):
            pass
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        structlog.get_logger().error("capture_error", error_type=type(exc).__name__)
        try:
            await ws.close(1011)
        except (WebSocketDisconnect, RuntimeError):
            pass
    finally:
        if sid is not None and connection is not None:
            await manager.release(sid, connection)
