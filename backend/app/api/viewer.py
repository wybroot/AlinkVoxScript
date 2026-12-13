"""Authenticated, read-only live viewers with bounded Redis fan-out."""

import asyncio
import base64
import binascii
import json
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from time import monotonic
from uuid import UUID

import structlog
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from redis.asyncio.client import PubSub
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.transcripts import SegmentInfo
from app.core.errors import AppError
from app.models import AuditLog, LiveSession, Segment
from app.services.audit import record
from app.services.live.capture import CaptureManager, CaptureRejected
from app.services.live.events import EventQueue
from app.services.live.sessions import get_session
from app.services.sessions import Sessions

router = APIRouter()


def credentials(ws: WebSocket) -> str:
    tokens = [p[7:] for p in ws.scope["subprotocols"] if p.startswith("bearer.")]
    if len(tokens) != 1 or not 1 <= len(tokens[0]) <= 8192:
        raise CaptureRejected(4401, "UNAUTHORIZED")
    try:
        raw = tokens[0]
        return base64.b64decode(
            raw + "=" * (-len(raw) % 4), altchars=b"-_", validate=True
        ).decode("ascii")
    except (ValueError, binascii.Error):
        raise CaptureRejected(4401, "UNAUTHORIZED") from None


async def authenticate(manager: CaptureManager, token: str) -> None:
    async with AsyncSession(manager.engine) as db:
        try:
            await Sessions(db, manager.redis, manager.settings).current(token)
        except AppError:
            raise CaptureRejected(4401, "UNAUTHORIZED") from None


async def viewer_join(
    manager: CaptureManager, ws: WebSocket, sid: UUID, token: str
) -> None:
    async with AsyncSession(manager.engine) as db, db.begin():
        # current() locks the account row, serializing concurrent tabs.
        user, _ = await Sessions(db, manager.redis, manager.settings).current(token)
        recent = await db.scalar(
            select(AuditLog.id)
            .where(
                AuditLog.actor_id == user.id,
                AuditLog.action == "live.viewer_join",
                AuditLog.target_id == sid,
                AuditLog.created_at > datetime.now(UTC) - timedelta(minutes=1),
            )
            .limit(1)
        )
        if recent is None:
            record(
                db,
                "live.viewer_join",
                actor=user.id,
                target_type="live_session",
                target=sid,
                ip=ws.client.host if ws.client else "",
                agent=ws.headers.get("user-agent", ""),
            )


async def listen(sub: PubSub, queue: EventQueue) -> None:
    while True:
        packet = await sub.get_message(timeout=1)
        if packet is None:
            continue
        if packet["type"] != "message":
            # A Redis resubscribe implies a gap. Force database catch-up.
            raise CaptureRejected(1013, "SUBSCRIPTION_INTERRUPTED")
        queue.offer(json.loads(packet["data"]))
        if queue.overflow:
            raise CaptureRejected(1013, "SLOW_CONSUMER")


async def heartbeat(
    ws: WebSocket, manager: CaptureManager, token: str, queue: EventQueue
) -> None:
    waiting = False
    deadline = monotonic() + manager.timings.ping
    while True:
        try:
            async with asyncio.timeout(max(0, deadline - monotonic())):
                packet = await ws.receive()
        except TimeoutError:
            if waiting:
                raise CaptureRejected(1001, "HEARTBEAT_TIMEOUT") from None
            await authenticate(manager, token)
            queue.offer({"type": "ping"})
            deadline = monotonic() + manager.timings.pong
            waiting = True
            continue
        if packet["type"] == "websocket.disconnect":
            return
        text = packet.get("text") or ""
        try:
            if len(text.encode()) > 4096 or json.loads(text) != {"type": "pong"}:
                raise ValueError
        except ValueError:
            raise CaptureRejected(4403, "READ_ONLY") from None
        if waiting:
            waiting = False
            deadline = monotonic() + manager.timings.ping


async def deliver(
    ws: WebSocket,
    manager: CaptureManager,
    item: LiveSession,
    since: int,
    queue: EventQueue,
) -> None:
    await ws.send_json(
        {
            "type": "session_state",
            "session_id": str(item.id),
            "title": item.title,
            "status": item.status,
            "language": item.language,
            "diarize": item.diarize,
            "started_at": item.started_at.isoformat() if item.started_at else None,
        }
    )
    end_ms = 0
    while True:
        async with AsyncSession(manager.engine) as db:
            rows = (
                await db.scalars(
                    select(Segment)
                    .where(
                        Segment.transcript_id == item.transcript_id, Segment.seq > since
                    )
                    .order_by(Segment.seq)
                    .limit(501)
                )
            ).all()
        page = rows[:500]
        await ws.send_json(
            {
                "type": "backlog",
                "has_more": len(rows) > 500,
                "segments": [
                    SegmentInfo.model_validate(row).model_dump(mode="json")
                    for row in page
                ],
            }
        )
        if page:
            since = page[-1].seq
            end_ms = page[-1].end_ms
        if len(rows) <= 500:
            break
    if item.status == "ended":
        await ws.send_json(
            {"type": "session_ended", "transcript_id": str(item.transcript_id)}
        )
        return
    cached = await manager.redis.get(f"live:partial:{item.id}")
    if cached and not queue.pending:
        queue.offer(json.loads(cached))
    last_partial = None
    while True:
        await queue.ready.wait()
        event = queue.pop()
        kind = event["type"]
        if kind == "seg_final":
            if event["seq"] < since or (
                event["seq"] == since and event["end_ms"] <= end_ms
            ):
                continue
            since, end_ms = event["seq"], event["end_ms"]
            last_partial = None
        elif kind == "seg_partial":
            if event["end_ms"] <= end_ms or event == last_partial:
                continue
            last_partial = event
        await ws.send_json(event)
        if kind == "session_ended":
            return


async def stream(
    ws: WebSocket, manager: CaptureManager, sid: UUID, since: int, token: str
) -> None:
    async with manager.redis.pubsub() as sub:
        await sub.subscribe(f"live:events:{sid}")
        ack = await sub.get_message(timeout=3)
        if not ack or ack["type"] != "subscribe":
            raise CaptureRejected(1013, "SUBSCRIPTION_UNAVAILABLE")
        async with AsyncSession(manager.engine) as db:
            item = await get_session(db, sid)
            if item.status not in ("live", "ending", "ended"):
                raise CaptureRejected(4010, "SESSION_STATE_INVALID")
        await viewer_join(manager, ws, sid, token)
        queue = EventQueue()
        tasks = [
            asyncio.create_task(listen(sub, queue)),
            asyncio.create_task(heartbeat(ws, manager, token, queue)),
            asyncio.create_task(deliver(ws, manager, item, since, queue)),
        ]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


@router.websocket("/ws/live/{session_id}")
async def viewer(ws: WebSocket, session_id: str) -> None:
    manager: CaptureManager = ws.app.state.capture_manager
    # Browsers require an offered protocol to be selected for the upgrade.
    offered = ws.scope["subprotocols"]
    await ws.accept(subprotocol=offered[0] if len(offered) == 1 else None)
    code = 1000
    try:
        token = credentials(ws)
        await authenticate(manager, token)
        try:
            sid = UUID(session_id)
            since = int(ws.query_params.get("since_seq", "0"))
            if not 0 <= since <= 2147483647:
                raise ValueError
        except ValueError:
            raise CaptureRejected(4400, "VALIDATION_ERROR") from None
        await stream(ws, manager, sid, since, token)
    except CaptureRejected as exc:
        code = exc.close_code
    except AppError:
        code = 4010
    except WebSocketDisconnect:
        return
    except Exception as exc:
        structlog.get_logger().warning(
            "viewer_unavailable", error_type=type(exc).__name__
        )
        code = 1013
    with suppress(WebSocketDisconnect, RuntimeError):
        await ws.close(code)
