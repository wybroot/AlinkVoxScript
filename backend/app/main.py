from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from uuid import uuid4

import structlog
from fastapi import FastAPI, Request, Response
from redis.asyncio import Redis

from app.api.health import router as health_router
from app.api.storage import router as storage_router
from app.core.config import Settings, get_settings
from app.core.db import create_engine
from app.core.errors import ErrorCode, error_response, register_error_handlers
from app.core.logging import configure_logging
from app.services.storage.blob import create_stores


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.engine = create_engine(settings)
        app.state.redis = Redis.from_url(
            settings.redis_url.get_secret_value(),
            socket_connect_timeout=3,
            socket_timeout=3,
        )
        try:
            yield
        finally:
            await app.state.redis.aclose()
            await app.state.engine.dispose()

    app = FastAPI(title="AlinkVoxScript 声笺", version="0.0.1", lifespan=lifespan)
    app.state.blob_stores = create_stores(settings)
    register_error_handlers(app)

    @app.middleware("http")
    async def trace_request(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        trace_id = str(uuid4())
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(trace_id=trace_id)
        try:
            response = await call_next(request)
        except Exception as exc:
            # 只记录异常类型，异常文本可能包含凭据或请求正文。
            structlog.get_logger().error(
                "unhandled_error", error_type=type(exc).__name__
            )
            response = error_response(
                ErrorCode.INTERNAL_ERROR, "服务器内部错误", {"trace_id": trace_id}, 500
            )
        response.headers["X-Trace-ID"] = trace_id
        structlog.get_logger().info("request_completed", status=response.status_code)
        return response

    app.include_router(health_router)
    app.include_router(storage_router)
    return app
