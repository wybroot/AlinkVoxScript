from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, ErrorCode
from app.models import User
from app.services.sessions import Sessions, user_info

router = APIRouter(prefix="/api/auth", tags=["auth"])
bearer = HTTPBearer(auto_error=False)


async def sessions(request: Request) -> AsyncIterator[Sessions]:
    async with AsyncSession(request.app.state.engine, expire_on_commit=False) as db:
        yield Sessions(
            db,
            request.app.state.redis,
            request.app.state.settings,
            ip=request.client.host if request.client else "",
            agent=request.headers.get("user-agent", ""),
        )


Service = Annotated[Sessions, Depends(sessions)]


def access_token(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> str:
    if credentials is None:
        raise AppError(ErrorCode.AUTH_TOKEN_INVALID, "缺少访问令牌")
    return credentials.credentials


Access = Annotated[str, Depends(access_token)]


async def current_user(service: Service, access: Access) -> User:
    user, _ = await service.current(access)
    return user


CurrentUser = Annotated[User, Depends(current_user)]


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: SecretStr = Field(max_length=1024)


class Refresh(BaseModel):
    refresh_token: SecretStr = Field(min_length=1, max_length=256)


class ChangePassword(BaseModel):
    old_password: SecretStr = Field(max_length=1024)
    new_password: SecretStr = Field(max_length=72)


@router.post("/login")
async def login(body: Login, service: Service) -> dict[str, object]:
    return await service.login(body.username, body.password.get_secret_value())


@router.post("/refresh")
async def refresh(body: Refresh, service: Service) -> dict[str, object]:
    return await service.refresh(body.refresh_token.get_secret_value())


@router.post("/logout", status_code=204)
async def logout(body: Refresh, service: Service, access: Access) -> Response:
    await service.logout(access, body.refresh_token.get_secret_value())
    return Response(status_code=204)


@router.post("/change-password", status_code=204)
async def change_password(
    body: ChangePassword, service: Service, access: Access
) -> Response:
    await service.change_password(
        access,
        body.old_password.get_secret_value(),
        body.new_password.get_secret_value(),
    )
    return Response(status_code=204)


@router.get("/me")
async def me(user: CurrentUser) -> dict[str, object]:
    return user_info(user)
