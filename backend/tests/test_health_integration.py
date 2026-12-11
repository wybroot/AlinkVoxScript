import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.mark.integration
def test_real_database_and_redis_are_healthy() -> None:
    with TestClient(create_app()) as client:
        response = client.get("/healthz")
        assert response.status_code == 200
        assert response.json() == {
            "status": "ok",
            "checks": {"database": True, "redis": True},
        }
