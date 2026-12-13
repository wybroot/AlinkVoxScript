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
    storage_backend: Literal["local", "s3"] = "s3"
    storage_capacity_dir: Path | None = None
    s3_endpoint: str = "http://localhost:59000"
    s3_public_endpoint: str = "http://localhost:59000"
    s3_bucket: str = "voxnote"
    s3_access_key: SecretStr = SecretStr("minio-dev")
    s3_secret_key: SecretStr = SecretStr("minio-dev-password")
    presign_put_ttl_seconds: int = Field(default=900, gt=0, le=604800)
    presign_get_ttl_seconds: int = Field(default=3600, gt=0, le=604800)
    public_base_url: str = "http://localhost:5180"
    access_token_ttl_minutes: int = Field(default=15, gt=0)
    refresh_token_ttl_days: int = Field(default=7, gt=0)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    asr_device: Literal["cpu", "cuda"] = "cpu"
    whisper_model_dir: Path = Path("/models")
    asr_service_url: str = ""
    asr_service_token: SecretStr = SecretStr("")
    pyannote_python: Path = Path("/opt/pyannote/bin/python")


@lru_cache
def get_settings() -> Settings:
    return Settings()
