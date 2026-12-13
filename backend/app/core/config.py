from functools import lru_cache
from pathlib import Path
from typing import Literal, Self

from cryptography.fernet import Fernet
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", extra="ignore", hide_input_in_errors=True
    )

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

    @model_validator(mode="after")
    def production_config(self) -> Self:
        if self.app_env != "prod":
            return self
        if self.secret_key.get_secret_value().startswith("dev-only-"):
            raise ValueError("生产环境不能使用开发 SECRET_KEY")
        key = self.fernet_key.get_secret_value()
        if key == "ZGV2LW9ubHktZmVybmV0LWtleS1jaGFuZ2UtbWUhISE=":
            raise ValueError("生产环境不能使用开发 FERNET_KEY")
        try:
            Fernet(key.encode("ascii"))
        except ValueError:
            raise ValueError("生产环境需要有效的 FERNET_KEY") from None
        if self.storage_backend == "s3" and self.s3_secret_key.get_secret_value() in {
            "",
            "minio-dev-password",
        }:
            raise ValueError("生产环境需要独立的 S3_SECRET_KEY")
        if self.asr_service_url and len(self.asr_service_token.get_secret_value()) < 32:
            raise ValueError("独立推理服务需要有效的 ASR_SERVICE_TOKEN")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
