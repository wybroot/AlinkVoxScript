import asyncio
import hmac
import json
import tempfile
import wave
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from time import monotonic
from typing import Any, Literal

from fastapi import (
    Depends,
    FastAPI,
    HTTPException,
    Request,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, SecretStr, ValidationError
from pydantic_settings import BaseSettings
from starlette.requests import HTTPConnection

from app.core.errors import AppError
from app.services.asr.base import AudioRef, run_blocking, unavailable
from app.services.asr.faster_whisper import FasterWhisperConfig, FasterWhisperEngine


class Runtime(BaseSettings):
    asr_service_token: SecretStr = Field(min_length=32)
    whisper_model_dir: Path = Path("/models")
    asr_device: Literal["cpu", "cuda"] = "cpu"
    model_idle_unload_minutes: float = Field(default=15, gt=0)


class Options(BaseModel):
    config: FasterWhisperConfig
    hotwords: str | None = Field(default=None, max_length=528)
    language: str = Field(min_length=2, max_length=16)
    prompt: str | None = Field(default=None, max_length=4096)
    strategy: Literal["file", "live", "fixed_window", "local_agreement"] = "file"


class Resident:
    def __init__(self, settings: Runtime):
        self.settings = settings
        self.engine: FasterWhisperEngine | None = None
        self.lock = asyncio.Lock()
        self.used = monotonic()

    async def load(self, config: FasterWhisperConfig) -> FasterWhisperEngine:
        if self.engine is None or self.engine.config != config:
            self.engine = None
            model = FasterWhisperEngine(
                config,
                model_dir=self.settings.whisper_model_dir,
                device=self.settings.asr_device,
            )
            try:
                await run_blocking(lambda _: model.ensure_loaded())
            except Exception:
                raise unavailable() from None
            self.engine = model
        self.used = monotonic()
        return self.engine

    async def evict(self) -> None:
        ttl = self.settings.model_idle_unload_minutes * 60
        while True:
            await asyncio.sleep(min(30, ttl))
            async with self.lock:
                if monotonic() - self.used >= ttl:
                    self.engine = None

    async def infer(self, options: Options, path: Path) -> dict[str, Any]:
        async with self.lock:
            model = await self.load(options.config)
            try:
                result = await model.transcribe(
                    AudioRef(
                        path, live=options.strategy != "file", hotwords=options.hotwords
                    ),
                    language=options.language,
                    context_prompt=options.prompt,
                )
                return {**result.model_dump(mode="json"), "text": result.text}
            finally:
                self.used = monotonic()


def create_app() -> FastAPI:
    settings = Runtime()
    resident = Resident(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        task = asyncio.create_task(resident.evict())
        try:
            yield
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    app = FastAPI(lifespan=lifespan, openapi_url=None)

    def auth(conn: HTTPConnection) -> None:
        expected = "Bearer " + settings.asr_service_token.get_secret_value()
        if not hmac.compare_digest(
            conn.headers.get("authorization", "").encode(), expected.encode()
        ):
            raise HTTPException(401)

    @app.exception_handler(AppError)
    async def error(request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            {"code": exc.code.value},
            status_code=503 if exc.code.value == "ENGINE_UNAVAILABLE" else 422,
        )

    @app.get("/healthz")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/v1/models", dependencies=[Depends(auth)])
    async def models() -> dict[str, Any]:
        return {
            "loaded": resident.engine.config.model if resident.engine else None,
            "models": sorted(
                p.parent.name for p in settings.whisper_model_dir.glob("*/model.bin")
            ),
        }

    @app.post("/v1/load", dependencies=[Depends(auth)])
    async def load(config: FasterWhisperConfig) -> dict[str, str]:
        async with resident.lock:
            await resident.load(config)
        return {"loaded": config.model}

    @app.post("/v1/transcribe", dependencies=[Depends(auth)])
    async def transcribe(request: Request) -> dict[str, Any]:
        try:
            opts = Options.model_validate_json(request.headers.get("x-asr-options", ""))
        except ValidationError:
            raise HTTPException(422) from None
        with tempfile.NamedTemporaryFile(suffix=".wav") as source:
            async for chunk in request.stream():
                await asyncio.to_thread(source.write, chunk)
            source.flush()
            return await resident.infer(opts, Path(source.name))

    @app.websocket("/v1/stream", dependencies=[Depends(auth)])
    async def stream(ws: WebSocket) -> None:
        await ws.accept()
        try:
            opts = Options.model_validate_json(await ws.receive_text())
            if opts.strategy == "file":
                opts.strategy = "live"
            pcm = bytearray()
            threshold = 16000
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "stream.wav"
                while True:
                    msg = await ws.receive()
                    if msg["type"] == "websocket.disconnect":
                        return
                    final = msg.get("text") is not None
                    if final:
                        if json.loads(msg["text"]) != {"type": "stop"} or not pcm:
                            raise ValueError
                    else:
                        part = msg["bytes"]
                        if not part or len(part) % 2 or len(pcm) + len(part) > 960000:
                            raise ValueError
                        pcm.extend(part)
                        if len(pcm) < threshold:
                            continue
                        threshold = len(pcm) + 16000
                    with wave.open(str(path), "wb") as writer:
                        writer.setparams((1, 2, 16000, 0, "NONE", "NONE"))
                        writer.writeframes(pcm)
                    result = await resident.infer(opts, path)
                    await ws.send_json(
                        {"type": "final" if final else "partial", **result}
                    )
                    if final:
                        await ws.close()
                        return
        except WebSocketDisconnect:
            return
        except (ValueError, AppError) as exc:
            await ws.send_json(
                {
                    "type": "error",
                    "code": exc.code.value
                    if isinstance(exc, AppError)
                    else "VALIDATION_ERROR",
                }
            )
            await ws.close(1011 if isinstance(exc, AppError) else 1008)

    return app
