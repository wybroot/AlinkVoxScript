"""Local driver's capability URLs. Business authorization precedes URL signing."""

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, Response

from app.core.errors import AppError, ErrorCode
from app.services.storage.blob import LocalBlobStore

router = APIRouter(prefix="/api/storage/local")


@router.api_route(
    "/{key:path}", methods=["PUT", "GET", "HEAD"], include_in_schema=False
)
async def local_object(
    request: Request, key: str, expires: int, signature: str
) -> Response:
    store: LocalBlobStore = request.app.state.blob_stores["local"]
    method = "GET" if request.method == "HEAD" else request.method
    try:
        store.verify(method, key, expires, signature)
    except ValueError:
        raise AppError(ErrorCode.FORBIDDEN, "文件签名无效") from None
    if method == "PUT":
        # Only staging keys are ever writable through a client capability.
        if not key.rsplit("/", 1)[-1].startswith("incoming."):
            raise AppError(ErrorCode.FORBIDDEN, "不允许写入最终对象")
        await store.put_stream(
            key,
            request.stream(),
            content_type=request.headers.get(
                "content-type", "application/octet-stream"
            ),
        )
        return Response(status_code=200)
    try:
        await store.stat(key)
    except FileNotFoundError:
        raise AppError(ErrorCode.NOT_FOUND, "文件不存在") from None
    return FileResponse(
        store.path(key),
        filename=key.split("/")[-1] if key.startswith("exports/") else None,
    )
