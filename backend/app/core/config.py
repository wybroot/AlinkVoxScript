from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: Literal["dev", "prod"] = "dev"
    secret_key: SecretStr = Field(min_length=32)
    fernet_key: SecretStr = SecretStr("")
    database_url: SecretStr
    redis_url: SecretStr
    storage_dir: Path = Path("/data")
    public_base_url: str = "http://localhost:5173"
    access_token_ttl_minutes: int = Field(default=15, gt=0)
    refresh_token_ttl_days: int = Field(default=7, gt=0)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    asr_device: Literal["cpu", "cuda"] = "cpu"
    whisper_model_dir: Path = Path("/models")


@lru_cache
def get_settings() -> Settings:
    return Settings()
