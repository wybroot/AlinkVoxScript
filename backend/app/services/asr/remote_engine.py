import asyncio
import json
from collections.abc import AsyncIterator

import httpx

from app.core.config import Settings
from app.services.asr.base import (
    AudioRef,
    StreamConfig,
    StreamSession,
    TranscriptResult,
    unavailable,
    validate_request,
)
from app.services.asr.faster_whisper import FasterWhisperConfig, FasterWhisperEngine


class RemoteEngine:
    name = "remote_engine"
    capabilities = FasterWhisperEngine.capabilities

    def __init__(self, config: FasterWhisperConfig, settings: Settings):
        self.config = config
        self.url = settings.asr_service_url
        self.token = settings.asr_service_token.get_secret_value()
        if not self.url or len(self.token) < 32:
            raise unavailable()

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.url,
            headers={"Authorization": "Bearer " + self.token},
            timeout=httpx.Timeout(3600, connect=5),
            trust_env=False,
        )

    async def ensure_loaded(self) -> None:
        try:
            async with self.client() as client:
                response = await client.post(
                    "/v1/load", json=self.config.model_dump(), timeout=60
                )
                response.raise_for_status()
        except httpx.HTTPError:
            raise unavailable() from None

    async def transcribe(
        self,
        audio: AudioRef,
        *,
        language: str,
        diarize: bool = False,
        context_prompt: str | None = None,
    ) -> TranscriptResult:
        validate_request(language, diarize)

        async def chunks() -> AsyncIterator[bytes]:
            with audio.path.open("rb") as stream:
                while chunk := await asyncio.to_thread(stream.read, 256 * 1024):
                    yield chunk

        options = dict(
            config=self.config.model_dump(),
            language=language,
            prompt=context_prompt,
            strategy="live" if audio.live else "file",
        )
        if audio.live and audio.hotwords:
            options["hotwords"] = audio.hotwords
        try:
            async with self.client() as client:
                response = await client.post(
                    "/v1/transcribe",
                    content=chunks(),
                    headers={
                        "Content-Type": "audio/wav",
                        "X-ASR-Options": json.dumps(options),
                    },
                )
                response.raise_for_status()
                data = response.json()
                if isinstance(data, dict):
                    data.pop("text", None)
                result = TranscriptResult.model_validate(data)
        except (ValueError, httpx.HTTPError, OSError):
            raise unavailable() from None
        if audio.on_progress:
            await asyncio.to_thread(
                audio.on_progress, result.duration_ms, result.duration_ms
            )
        return result

    def stream_session(self, cfg: StreamConfig) -> StreamSession:
        raise unavailable()
