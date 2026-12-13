from typing import Annotated
from uuid import UUID

from fastapi import Depends, Response
from sqlalchemy.exc import IntegrityError

from app.api.auth import CurrentUser
from app.core.errors import AppError, ErrorCode
from app.models import User
from app.services.audit import record
from app.services.sessions import Sessions


def administrator(user: CurrentUser, response: Response) -> User:
    if user.role != "admin":
        raise AppError(ErrorCode.FORBIDDEN, "仅管理员可操作")
    response.headers["Cache-Control"] = "no-store"
    return user


Admin = Annotated[User, Depends(administrator)]


async def save(
    service: Sessions, user: User, kind: str, action: str, target: UUID
) -> None:
    record(
        service.db,
        "admin." + kind + "." + action,
        actor=user.id,
        target_type=kind,
        target=target,
        ip=service.ip,
        agent=service.agent,
    )
    try:
        await service.db.commit()
    except IntegrityError:
        await service.db.rollback()
        raise AppError(ErrorCode.CONFIG_CONFLICT, "名称或配置已存在") from None
