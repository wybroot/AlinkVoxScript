import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import pytest

from app.services.live.capture import CaptureRejected, CaptureState, CaptureTimings
from tests.test_jobs import jobs_env as jobs_env  # noqa: F401
from tests.test_live_capture import eventually
from tests.test_live_sessions import live_env as live_env  # noqa: F401
from tests.test_transcription_pipeline import pipeline as pipeline  # noqa: F401

pytestmark = pytest.mark.integration


async def test_expiry_blocks_reconnect_even_if_failure_commit_is_delayed(
    live_env, monkeypatch
):
    env = live_env
    manager = env["manager"]
    manager.timings = CaptureTimings(grace=0.01)
    sid = uuid4()
    state, connection = await manager.acquire(sid, ending=False)
    blocked = asyncio.Event()
    calls = 0

    async def fail(*args):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("private-db-password")
        await blocked.wait()

    monkeypatch.setattr("app.services.live.capture.fail_session", fail)
    await manager.release(sid, connection)
    await eventually(lambda: calls == 2)
    assert state.retired
    with pytest.raises(CaptureRejected) as exc:
        await manager.acquire(sid, ending=False)
    assert exc.value.close_code == 4010
    blocked.set()
    await eventually(lambda: sid not in manager.states)


async def test_old_timers_and_connections_cannot_retire_new_capture(live_env):
    manager = live_env["manager"]
    sid = uuid4()
    state, old = await manager.acquire(sid, ending=False)
    await manager.release(sid, old)
    deadline = state.disconnect_deadline
    state.disconnect_deadline = 0
    with pytest.raises(CaptureRejected):
        await manager.acquire(sid, ending=False)
    state.disconnect_deadline = deadline
    state, new = await manager.acquire(sid, ending=False)
    await manager.release(sid, old)
    assert state.connection is new
    # Stale timer with a live replacement / replaced state must be inert.
    await manager._expire(sid, state, 0)
    await manager._expire(sid, CaptureState(), 0)
    assert state.connection is new and not state.retired
    await manager.invalidate(uuid4())
    await manager.abort(uuid4(), "TEST")
    await manager.close()
    assert new.revoked.is_set() and new.close_code == 4010
    assert manager.states == {} and not manager.ready


async def test_recovery_retries_database_and_migration_readiness(live_env, monkeypatch):
    env = live_env
    manager = env["manager"]
    manager.ready = False
    has_table = Mock(side_effect=[False, RuntimeError("private-db"), True])
    monkeypatch.setattr(
        "app.services.live.capture.inspect",
        lambda _: SimpleNamespace(has_table=has_table),
    )
    recover = AsyncMock()
    monkeypatch.setattr("app.services.live.capture.recover_active", recover)
    await asyncio.wait_for(manager.recover(), 6)
    assert manager.ready and has_table.call_count == 3
    recover.assert_awaited_once_with(manager.engine, env["redis"])


async def test_abort_idempotence_and_ending_timer_closes_active_capture(
    live_env, monkeypatch
):
    manager = live_env["manager"]
    manager.timings = CaptureTimings(grace=0.01)
    sid = uuid4()
    _, connection = await manager.acquire(sid, ending=False)
    await manager.ending(sid)
    await manager.ending(sid)
    await eventually(lambda: connection.revoked.is_set())
    assert sid not in manager.states and connection.close_code == 4010
    sid = UUID(int=7)
    state, connection = await manager.acquire(sid, ending=False)
    await manager.release(sid, connection)
    fail = AsyncMock()
    monkeypatch.setattr("app.services.live.capture.fail_session", fail)
    await manager.abort(sid, "VAD_UNAVAILABLE")
    await manager.abort(sid, "VAD_UNAVAILABLE")
    await eventually(lambda: sid not in manager.states)
    assert fail.await_count == 1 and state.retired
