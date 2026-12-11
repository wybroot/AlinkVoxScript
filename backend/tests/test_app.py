from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel, ValidationError

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.main import create_app


def test_config_rejects_short_secret() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, secret_key="short", database_url="x", redis_url="x")


def test_error_envelopes_and_trace(settings: Settings) -> None:
    app = create_app(settings)

    @app.get("/business-error")
    async def business_error() -> None:
        raise AppError(ErrorCode.VERSION_LOCKED, "工作副本已锁定")

    @app.get("/crash")
    async def crash() -> None:
        raise RuntimeError("secret-that-must-not-leak")

    class Payload(BaseModel):
        count: int

    @app.post("/validate")
    async def validate(payload: Payload) -> Payload:
        return payload

    with TestClient(app) as client:
        response = client.get("/business-error")
        assert response.status_code == 423
        assert response.json() == {
            "code": "VERSION_LOCKED",
            "message": "工作副本已锁定",
            "detail": {},
        }
        response = client.get("/crash")
        assert response.status_code == 500
        assert response.json()["code"] == "INTERNAL_ERROR"
        assert response.json()["detail"]["trace_id"] == response.headers["X-Trace-ID"]
        assert "secret-that-must-not-leak" not in response.text
        response = client.post("/validate", json={"count": "private-input"})
        assert response.status_code == 422
        assert response.json()["code"] == "VALIDATION_ERROR"
        assert "private-input" not in response.text
        assert client.get("/unknown").json()["code"] == "NOT_FOUND"
        assert client.get("/openapi.json").status_code == 200


@pytest.mark.parametrize(
    "database_ok,redis_ok", [(True, True), (False, True), (True, False)]
)
def test_health_checks_dependencies(
    settings: Settings, database_ok: bool, redis_ok: bool
) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        connection = AsyncMock()
        connection.__aenter__.return_value = connection
        if not database_ok:
            connection.execute.side_effect = ConnectionError("private-db-address")
        app.state.engine = AsyncMock()
        app.state.engine.connect = lambda: connection
        app.state.redis.ping = AsyncMock(
            return_value=redis_ok,
            side_effect=None if redis_ok else ConnectionError("private-redis-address"),
        )
        response = client.get("/healthz")
        assert response.status_code == (200 if database_ok and redis_ok else 503)
        assert response.json()["checks"] == {"database": database_ok, "redis": redis_ok}
        assert "private" not in response.text
