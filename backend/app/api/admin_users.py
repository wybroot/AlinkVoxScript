from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator
from sqlalchemy import func, select

from app.api.auth import Access, Service
from app.core.errors import AppError, ErrorCode
from app.services.admin_users import AdminUsers

router = APIRouter(prefix="/api/admin/users", tags=["admin-users"])
Role = Literal["admin", "user"]
Status = Literal["active", "disabled"]


async def admin_users(
    service: Service, access: Access, response: Response
) -> AdminUsers:
    # Take this transaction lock before current() locks the actor row. A pair of
    # admins modifying each other must never acquire actor/target in reverse order.
    await service.db.execute(select(func.pg_advisory_xact_lock(0x414C494E4B555352)))
    actor, _ = await service.current(access)
    if actor.role != "admin":
        raise AppError(ErrorCode.FORBIDDEN, "仅管理员可管理用户")
    response.headers["Cache-Control"] = "no-store"
    return AdminUsers(service, actor)


Admin = Annotated[AdminUsers, Depends(admin_users)]


class CreateUser(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=64)
    display_name: str = Field(min_length=1, max_length=64)
    role: Role
    initial_password: SecretStr | None = Field(default=None, max_length=72)


class PatchUser(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: str | None = Field(default=None, min_length=1, max_length=64)
    role: Role | None = None
    status: Status | None = None

    @model_validator(mode="after")
    def nonempty_changes(self) -> "PatchUser":
        if not self.model_fields_set or any(
            getattr(self, name) is None for name in self.model_fields_set
        ):
            raise ValueError("必须提供至少一个非空变更字段")
        return self


@router.get("")
async def listing(
    service: Admin,
    q: Annotated[str, Query(max_length=64)] = "",
    status: Status | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, object]:
    return await service.listing(q=q, status=status, page=page, page_size=page_size)


@router.post("", status_code=201)
async def create(body: CreateUser, service: Admin) -> dict[str, object]:
    return await service.create(
        username=body.username,
        display_name=body.display_name,
        role=body.role,
        password=(
            body.initial_password.get_secret_value()
            if body.initial_password is not None
            else None
        ),
    )


@router.patch("/{user_id}")
async def patch(user_id: UUID, body: PatchUser, service: Admin) -> dict[str, object]:
    return await service.patch(user_id, body.model_dump(exclude_unset=True))


@router.post("/{user_id}/reset-password")
async def reset(user_id: UUID, service: Admin) -> dict[str, str]:
    return await service.reset(user_id)
