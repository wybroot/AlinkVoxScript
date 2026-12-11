import asyncio
from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel
from sqlalchemy import text

router = APIRouter()


class HealthResponse(BaseModel):
    status: Literal["ok", "unavailable"]
    checks: dict[str, bool]


async def check_database(request: Request) -> bool:
    try:
        async with asyncio.timeout(3):
            async with request.app.state.engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


async def check_redis(request: Request) -> bool:
    try:
        async with asyncio.timeout(3):
            return bool(await request.app.state.redis.ping())
    except Exception:
        return False


@router.get("/healthz", response_model=HealthResponse)
async def health(request: Request, response: Response) -> HealthResponse:
    database, redis = await asyncio.gather(
        check_database(request), check_redis(request)
    )
    healthy = database and redis
    response.status_code = 200 if healthy else 503
    return HealthResponse(
        status="ok" if healthy else "unavailable",
        checks={"database": database, "redis": redis},
    )
