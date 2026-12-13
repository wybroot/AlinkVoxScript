"""Redis is the fan-out transport; only confirmed segments are durable."""

import asyncio
import json
from collections import deque
from typing import Any
from uuid import UUID

from redis.asyncio import Redis
from redis.exceptions import RedisError

Event = dict[str, Any]


class EventQueue:
    """Bound memory without silently losing a confirmed event."""

    def __init__(self) -> None:
        self.pending: deque[Event] = deque()
        self.ready = asyncio.Event()
        self.overflow = False

    def offer(self, event: Event) -> None:
        if len(self.pending) >= 200:
            for old in self.pending:
                if old["type"] == "seg_partial":
                    self.pending.remove(old)
                    break
            else:
                if event["type"] != "seg_partial":
                    self.overflow = True
                return
        self.pending.append(event)
        self.ready.set()

    def pop(self) -> Event:
        event = self.pending.popleft()
        if not self.pending:
            self.ready.clear()
        return event


async def publish(redis: Redis, sid: UUID, event: Event) -> None:
    value = json.dumps(event, ensure_ascii=False)
    async with redis.pipeline(transaction=True) as pipe:
        if event["type"] == "seg_partial":
            pipe.set(f"live:partial:{sid}", value, ex=600)
        elif event["type"] in ("seg_final", "session_ended"):
            pipe.delete(f"live:partial:{sid}")
        pipe.publish(f"live:events:{sid}", value)
        await pipe.execute()


async def notify_failure(redis: Redis, sid: UUID, transcript_id: UUID | None) -> None:
    try:
        await publish(
            redis,
            sid,
            {
                "type": "session_ended",
                "failed": True,
                "transcript_id": str(transcript_id) if transcript_id else None,
            },
        )
    except RedisError:
        # Redis may itself be the cause. Never roll back a durable failure.
        return
