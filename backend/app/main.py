import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

import structlog
from fastapi import FastAPI, Request, Response
from redis.asyncio import Redis

from app.api.admin_reports import router as admin_reports_router
from app.api.admin_settings import router as admin_settings_router
from app.api.admin_users import router as admin_users_router
from app.api.auth import router as auth_router
from app.api.capture import router as capture_router
from app.api.engines import router as engines_router
from app.api.exports import router as exports_router
from app.api.folders import folders
from app.api.health import router as health_router
from app.api.jobs import router as jobs_router
from app.api.live import router as live_router
from app.api.members import router as members_router
from app.api.storage import router as storage_router
from app.api.summaries import router as summaries_router
from app.api.tags import router as tags_router
from app.api.templates import router as templates_router
from app.api.transcripts import router as transcripts_router
from app.api.uploads import router as uploads_router
from app.api.versions import router as versions_router
from app.api.viewer import router as viewer_router
from app.core.config import Settings, get_settings
from app.core.db import create_engine
from app.core.errors import ErrorCode, error_response, register_error_handlers
from app.core.logging import configure_logging
from app.services.dispatch import dispatch_loop, publish_job
from app.services.live.capture import CaptureManager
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
        manager = CaptureManager(app.state.engine, app.state.redis, settings)
        app.state.capture_manager = manager
        recovery = asyncio.create_task(manager.recover())
        dispatcher = asyncio.create_task(
            dispatch_loop(
                app.state.engine,
                app.state.publish_job,
                app.state.publish_export,
                app.state.publish_summary,
            )
        )
        try:
            yield
        finally:
            dispatcher.cancel()
            recovery.cancel()
            await asyncio.gather(dispatcher, recovery, return_exceptions=True)
            await manager.close()
            await app.state.redis.aclose()
            await app.state.engine.dispose()

    app = FastAPI(title="AlinkVoxScript 声笺", version="0.0.1", lifespan=lifespan)
    app.state.settings = settings
    app.state.capture_manager = None
    app.state.blob_stores = create_stores(settings)

    async def publish(job_id: UUID) -> None:
        await publish_job(job_id, settings)

    app.state.publish_job = publish

    async def publish_export(job_id: UUID) -> None:
        await publish_job(job_id, settings, kind="export")

    async def publish_summary(job_id: UUID) -> None:
        await publish_job(job_id, settings, kind="summarize")

    app.state.publish_summary = publish_summary

    app.state.publish_export = publish_export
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

    app.include_router(auth_router)
    app.include_router(exports_router)
    app.include_router(capture_router)
    app.include_router(viewer_router)
    app.include_router(admin_users_router)
    app.include_router(admin_reports_router)
    app.include_router(admin_settings_router)
    app.include_router(engines_router)
    app.include_router(health_router)
    app.include_router(jobs_router)
    app.include_router(live_router)
    app.include_router(folders)
    app.include_router(tags_router)
    app.include_router(templates_router)
    app.include_router(summaries_router)
    app.include_router(storage_router)
    app.include_router(uploads_router)
    app.include_router(transcripts_router)
    app.include_router(versions_router)
    app.include_router(members_router)
    return app
