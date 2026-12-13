from enum import StrEnum
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException


class ErrorCode(StrEnum):
    AUTH_INVALID_CREDENTIALS = "AUTH_INVALID_CREDENTIALS"
    AUTH_TOKEN_INVALID = "AUTH_TOKEN_INVALID"
    AUTH_TOKEN_REVOKED = "AUTH_TOKEN_REVOKED"
    ACCOUNT_DISABLED = "ACCOUNT_DISABLED"
    MUST_CHANGE_PASSWORD = "MUST_CHANGE_PASSWORD"
    FORBIDDEN = "FORBIDDEN"
    NOT_FOUND = "NOT_FOUND"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    VERSION_CONFLICT = "VERSION_CONFLICT"
    CONFIG_CONFLICT = "CONFIG_CONFLICT"
    VERSION_LOCKED = "VERSION_LOCKED"
    FOLDER_NOT_EMPTY = "FOLDER_NOT_EMPTY"
    TAG_DUPLICATE = "TAG_DUPLICATE"
    FILE_FORMAT_UNSUPPORTED = "FILE_FORMAT_UNSUPPORTED"
    FILE_TOO_LARGE = "FILE_TOO_LARGE"
    ENGINE_UNAVAILABLE = "ENGINE_UNAVAILABLE"
    ENGINE_TEST_FAILED = "ENGINE_TEST_FAILED"
    SESSION_STATE_INVALID = "SESSION_STATE_INVALID"
    LIVE_BACKEND_UNAVAILABLE = "LIVE_BACKEND_UNAVAILABLE"
    LIVE_CONCURRENCY_LIMIT = "LIVE_CONCURRENCY_LIMIT"
    TRANSCRIPT_PROCESSING = "TRANSCRIPT_PROCESSING"
    CAPTURE_TOKEN_INVALID = "CAPTURE_TOKEN_INVALID"
    SESSION_CAPTURE_BUSY = "SESSION_CAPTURE_BUSY"
    RATE_LIMITED = "RATE_LIMITED"
    INTERNAL_ERROR = "INTERNAL_ERROR"
    STORAGE_QUOTA_EXCEEDED = "STORAGE_QUOTA_EXCEEDED"
    STORAGE_BACKEND_UNAVAILABLE = "STORAGE_BACKEND_UNAVAILABLE"
    UPLOAD_NOT_FOUND = "UPLOAD_NOT_FOUND"
    UPLOAD_INCOMPLETE = "UPLOAD_INCOMPLETE"
    FILE_EXPIRED = "FILE_EXPIRED"
    FILE_REFERENCE_UNAVAILABLE = "FILE_REFERENCE_UNAVAILABLE"


STATUS_CODES = {
    ErrorCode.STORAGE_QUOTA_EXCEEDED: 413,
    ErrorCode.STORAGE_BACKEND_UNAVAILABLE: 503,
    ErrorCode.UPLOAD_NOT_FOUND: 404,
    ErrorCode.UPLOAD_INCOMPLETE: 409,
    ErrorCode.FILE_EXPIRED: 410,
    ErrorCode.FILE_REFERENCE_UNAVAILABLE: 409,
    ErrorCode.AUTH_INVALID_CREDENTIALS: 401,
    ErrorCode.AUTH_TOKEN_INVALID: 401,
    ErrorCode.AUTH_TOKEN_REVOKED: 401,
    ErrorCode.ACCOUNT_DISABLED: 403,
    ErrorCode.MUST_CHANGE_PASSWORD: 403,
    ErrorCode.FORBIDDEN: 403,
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.VALIDATION_ERROR: 422,
    ErrorCode.VERSION_CONFLICT: 409,
    ErrorCode.CONFIG_CONFLICT: 409,
    ErrorCode.VERSION_LOCKED: 423,
    ErrorCode.FOLDER_NOT_EMPTY: 409,
    ErrorCode.TAG_DUPLICATE: 409,
    ErrorCode.FILE_FORMAT_UNSUPPORTED: 415,
    ErrorCode.FILE_TOO_LARGE: 413,
    ErrorCode.ENGINE_UNAVAILABLE: 503,
    ErrorCode.ENGINE_TEST_FAILED: 422,
    ErrorCode.SESSION_STATE_INVALID: 409,
    ErrorCode.LIVE_BACKEND_UNAVAILABLE: 503,
    ErrorCode.LIVE_CONCURRENCY_LIMIT: 409,
    ErrorCode.TRANSCRIPT_PROCESSING: 409,
    ErrorCode.CAPTURE_TOKEN_INVALID: 401,
    ErrorCode.SESSION_CAPTURE_BUSY: 409,
    ErrorCode.RATE_LIMITED: 429,
    ErrorCode.INTERNAL_ERROR: 500,
}


class AppError(Exception):
    def __init__(
        self, code: ErrorCode, message: str, detail: dict[str, Any] | None = None
    ) -> None:
        self.code = code
        self.message = message
        self.detail = detail or {}


def error_response(
    code: ErrorCode, message: str, detail: dict[str, Any], status: int
) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"code": code.value, "message": message, "detail": detail},
    )


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def app_error(request: Request, exc: AppError) -> JSONResponse:
        return error_response(exc.code, exc.message, exc.detail, STATUS_CODES[exc.code])

    @app.exception_handler(RequestValidationError)
    async def validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        # 不返回 input，避免密码或令牌回显。
        errors = [{"loc": list(e["loc"]), "type": e["type"]} for e in exc.errors()]
        return error_response(
            ErrorCode.VALIDATION_ERROR, "请求参数校验失败", {"errors": errors}, 422
        )

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        code = ErrorCode.NOT_FOUND if exc.status_code == 404 else ErrorCode.FORBIDDEN
        return error_response(code, "请求无法处理", {}, exc.status_code)
