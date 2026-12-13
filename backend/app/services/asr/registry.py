"""Build one adapter from an explicit task/session configuration snapshot."""

from typing import Any

from pydantic import ValidationError

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.services.asr.base import ASREngine, unavailable
from app.services.asr.faster_whisper import FasterWhisperConfig, FasterWhisperEngine
from app.services.asr.funasr import FunASRConfig, FunASREngine
from app.services.asr.mock import MockASREngine, MockConfig
from app.services.asr.remote_engine import RemoteEngine


def build_engine(
    provider: str, config: dict[str, Any], settings: Settings
) -> ASREngine:
    try:
        if provider == "funasr":
            return FunASREngine(FunASRConfig.model_validate(config))
        if provider == "mock_asr":
            return MockASREngine(MockConfig.model_validate(config))
        if provider == "faster_whisper":
            if settings.asr_service_url:
                return RemoteEngine(
                    FasterWhisperConfig.model_validate(config), settings
                )
            return FasterWhisperEngine(
                FasterWhisperConfig.model_validate(config),
                model_dir=settings.whisper_model_dir,
                device=settings.asr_device,
            )
    except ValidationError:
        raise AppError(ErrorCode.VALIDATION_ERROR, "识别引擎配置无效") from None
    raise unavailable()
