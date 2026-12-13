"""Minimal audit records committed atomically with the business transaction."""

import ipaddress
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog


def record(
    db: AsyncSession,
    action: str,
    *,
    actor: UUID | None = None,
    target_type: str,
    target: UUID | None = None,
    ip: str = "",
    agent: str = "",
) -> AuditLog:
    # Never derive audit detail from arbitrary request bodies (passwords/tokens).
    try:
        address = str(ipaddress.ip_address(ip))
    except ValueError:
        address = None
    item = AuditLog(
        actor_id=actor,
        action=action,
        target_type=target_type,
        target_id=target,
        ip=address,
        user_agent="".join(c for c in agent if ord(c) >= 32 and ord(c) != 127)[:1024],
    )
    db.add(item)
    return item
