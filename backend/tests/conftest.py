import pytest

from app.core.config import Settings


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,
        secret_key="test-key-longer-than-thirty-two-bytes",
        database_url="postgresql+asyncpg://unused:unused@localhost/unused",
        redis_url="redis://localhost:1/0",
    )
