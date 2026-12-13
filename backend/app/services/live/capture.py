"""Single-process capture ownership and bounded reconnect lifetime (v1)."""

import asyncio
from dataclasses import dataclass, field
from time import monotonic
from uuid import UUID, uuid4

import structlog
from redis.asyncio import Redis
from sqlalchemy import inspect
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.services.live.buffer import PCMBuffer
from app.services.live.events import Event, EventQueue, notify_failure
from app.services.live.finalize import Recording, finalize
from app.services.live.pipeline import LivePipeline
from app.services.live.sessions import fail_session, get_session, recover_active
from app.services.live.vad import StreamingSegmenter


class CaptureRejected(Exception):
    def __init__(self, close_code: int, code: str) -> None:
        self.close_code, self.code = close_code, code
        super().__init__(code)


@dataclass(frozen=True)
class CaptureTimings:
    ping: float = 15
    pong: float = 15
    grace: float = 30
    poll: float = 0.5
    start: float = 15


@dataclass
class Connection:
    events: EventQueue = field(default_factory=EventQueue)
    id: UUID = field(default_factory=uuid4)
    revoked: asyncio.Event = field(default_factory=asyncio.Event)
    close_code: int = 4001


@dataclass
class CaptureState:
    stream_status: str | None = None
    stream_issue: str | None = None
    stream_task: asyncio.Task[None] | None = None
    recording: Recording | None = None
    finishing: bool = False
    pipeline: LivePipeline | None = None
    pcm: PCMBuffer = field(default_factory=PCMBuffer)
    segmenter: StreamingSegmenter = field(default_factory=StreamingSegmenter)
    connection: Connection | None = None
    disconnect_deadline: float | None = None
    reconnect_grace: float | None = None
    ending_deadline: float | None = None
    timer: asyncio.Task[None] | None = None
    feed_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    retired: bool = False

    def notify(self, event: Event) -> None:
        if self.connection is not None:
            self.connection.events.offer(event)

    async def ingest(self, data: bytes, arrived: float, *, save_audio: bool) -> None:
        """Caller holds feed_lock and has checked the live session row."""
        frames = self.pcm.append(data)
        if self.pipeline:
            self.pipeline.latency.received(self.pcm.received_samples, arrived)
        if save_audio:
            if not self.recording:
                self.recording = Recording()
            await self.recording.append(frames)
        cuts = await asyncio.to_thread(self.segmenter.feed, frames)
        if self.pipeline:
            await self.pipeline.submit(cuts, self.segmenter)

    async def stop_stream(self) -> None:
        task = self.stream_task
        if task and task is not asyncio.current_task():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            self.stream_task = None

    async def dispose(self) -> None:
        await self.stop_stream()
        if self.pipeline:
            await self.pipeline.close()
        if self.recording:
            self.recording.close()
            self.recording = None


class CaptureManager:
    def __init__(
        self,
        engine: AsyncEngine,
        redis: Redis,
        settings: Settings,
        timings: CaptureTimings | None = None,
    ) -> None:
        self.engine, self.redis, self.settings = engine, redis, settings
        self.timings = timings or CaptureTimings()
        self.states: dict[UUID, CaptureState] = {}
        self._lock = asyncio.Lock()
        self._tasks: set[asyncio.Task[None]] = set()
        self.ready = False

    def require_ready(self) -> None:
        if not self.ready:
            raise AppError(ErrorCode.LIVE_BACKEND_UNAVAILABLE, "实时服务正在恢复")

    async def recover(self) -> None:
        # The development quickstart starts API before running Alembic.
        while True:
            try:
                async with self.engine.connect() as db:
                    present = await db.run_sync(
                        lambda conn: inspect(conn).has_table("live_sessions")
                    )
                if present:
                    await recover_active(self.engine, self.redis)
                    self.ready = True
                    return
            except Exception as exc:
                structlog.get_logger().warning(
                    "live_recovery_deferred", error_type=type(exc).__name__
                )
            await asyncio.sleep(2)

    async def acquire(
        self, sid: UUID, *, ending: bool
    ) -> tuple[CaptureState, Connection]:
        self.require_ready()
        async with self._lock:
            state = self.states.get(sid)
            now = monotonic()
            if state is None:
                if ending:
                    raise CaptureRejected(4010, "SESSION_STATE_INVALID")
                state = CaptureState()
                self.states[sid] = state
            if state.retired or (ending and state.pipeline is None):
                raise CaptureRejected(4010, "SESSION_STATE_INVALID")
            deadline = state.ending_deadline if ending else state.disconnect_deadline
            if deadline is not None and now >= deadline:
                raise CaptureRejected(4010, "SESSION_STATE_INVALID")
            if state.connection is not None:
                raise CaptureRejected(4009, "SESSION_CAPTURE_BUSY")
            if state.timer is not None and not ending:
                state.timer.cancel()
                state.timer = None
            state.disconnect_deadline = None
            connection = Connection()
            state.connection = connection
            return state, connection

    def _schedule(self, sid: UUID, state: CaptureState, deadline: float) -> None:
        if state.timer is not None:
            state.timer.cancel()
        task = asyncio.create_task(self._expire(sid, state, deadline))
        state.timer = task
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def release(self, sid: UUID, connection: Connection) -> None:
        async with self._lock:
            state = self.states.get(sid)
            if state is None or state.connection is not connection:
                return
            state.connection = None
            if state.ending_deadline is None and not state.retired:
                state.disconnect_deadline = monotonic() + (
                    state.reconnect_grace or self.timings.grace
                )
                self._schedule(sid, state, state.disconnect_deadline)

    async def invalidate(self, sid: UUID) -> None:
        async with self._lock:
            state = self.states.get(sid)
            if state is None or state.connection is None:
                return
            state.connection.revoked.set()
            state.connection = None
            state.disconnect_deadline = monotonic() + (
                state.reconnect_grace or self.timings.grace
            )
            self._schedule(sid, state, state.disconnect_deadline)

    async def ending(self, sid: UUID) -> None:
        async with self._lock:
            state = self.states.get(sid)
            if state is not None and state.ending_deadline is None:
                if state.pipeline:
                    state.pipeline.stopping = True
                state.ending_deadline = monotonic() + self.timings.grace
                self._schedule(sid, state, state.ending_deadline)

    async def finish(self, sid: UUID) -> None:
        await self.ending(sid)
        async with self._lock:
            state = self.states.setdefault(sid, CaptureState())
            if state.finishing or state.retired:
                return
            state.finishing = True
            if state.timer:
                state.timer.cancel()
            state.ending_deadline = (
                state.ending_deadline or monotonic() + self.timings.grace
            )
            task = asyncio.create_task(self._finish(sid, state))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def _finish(self, sid: UUID, state: CaptureState) -> None:
        try:
            await state.stop_stream()
            await finalize(self, sid, state)
        except Exception as exc:
            structlog.get_logger().error(
                "live_finalize_failed", error_type=type(exc).__name__
            )
            await self.abort(sid, "LIVE_FINALIZE_FAILED")
        finally:
            if not state.retired:
                state.retired = True
                await state.dispose()
                async with self._lock:
                    self.states.pop(sid, None)

    async def _expire(self, sid: UUID, state: CaptureState, deadline: float) -> None:
        await asyncio.sleep(max(0, deadline - monotonic()))
        async with self._lock:
            if self.states.get(sid) is not state:
                return
            if state.ending_deadline is None and (
                state.connection is not None or state.disconnect_deadline != deadline
            ):
                return
            if state.connection is not None:
                state.connection.close_code = 4010
                state.connection.revoked.set()
            state.retired = True
            if state.ending_deadline is not None:
                del self.states[sid]
        await state.dispose()
        if state.ending_deadline is not None:
            return  # M2-7 owns successful finalization, never mark ending failed here.
        await self._persist_failure(sid, state, "CAPTURE_DISCONNECTED")

    async def abort(self, sid: UUID, reason: str) -> None:
        async with self._lock:
            state = self.states.get(sid)
            if state is None or state.retired:
                return
            state.retired = True
            if state.timer is not None:
                state.timer.cancel()
            if state.connection is not None:
                state.connection.close_code = 4010
                state.connection.revoked.set()
            task = asyncio.create_task(self._persist_failure(sid, state, reason))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def _persist_failure(
        self, sid: UUID, state: CaptureState, reason: str
    ) -> None:
        await state.dispose()
        while True:
            try:
                async with AsyncSession(self.engine) as db, db.begin():
                    changed = await fail_session(db, self.redis, sid, reason)
                    if changed is True:
                        tid = (await get_session(db, sid)).transcript_id
                if changed is True:
                    await notify_failure(self.redis, sid, tid)
                async with self._lock:
                    if self.states.get(sid) is state:
                        del self.states[sid]
                return
            except Exception as exc:
                structlog.get_logger().warning(
                    "live_disconnect_deferred", error_type=type(exc).__name__
                )
                await asyncio.sleep(1)

    async def close(self) -> None:
        self.ready = False
        async with self._lock:
            states = list(self.states.values())
            for state in self.states.values():
                if state.connection is not None:
                    state.connection.close_code = 4010
                    state.connection.revoked.set()
            self.states.clear()
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await asyncio.gather(*(s.dispose() for s in states))
