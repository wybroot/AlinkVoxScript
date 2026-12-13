import json
from pathlib import Path

import pytest
from websockets.asyncio.server import serve

from app.core.errors import AppError
from app.services.asr.base import AudioRef
from app.services.asr.funasr import FunASRConfig, FunASREngine
from app.services.live.pipeline import write_wav


@pytest.mark.parametrize(
    "url", ["https://wrong", "ws://user:pass@host", "ws://host/?key=x"]
)
def test_endpoint(url):
    with pytest.raises(ValueError):
        FunASRConfig(base_url=url)


async def test_live_window(tmp_path: Path):
    pcm = bytes(48000)
    path = tmp_path / "audio.wav"
    write_wav(path, pcm)
    responses = iter(
        [{"mode": "offline", "is_final": True, "text": "声笺"}, {"text": "wrong"}]
    )

    async def decode(ws):
        header = json.loads(await ws.recv())
        assert header["audio_fs"] == 16000
        assert json.loads(header["hotwords"]) == {"声笺": 20}
        data = await ws.recv()
        data += await ws.recv()
        assert data == pcm
        assert json.loads(await ws.recv()) == {"is_speaking": False}
        await ws.send(json.dumps(next(responses)))

    async with serve(decode, "127.0.0.1", 0, subprotocols=["binary"]) as server:
        url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        engine = FunASREngine(FunASRConfig(base_url=url, hotwords={"声笺": 20}))
        result = await engine.transcribe(AudioRef(path, live=True), language="zh")
        assert result.text == "声笺" and result.segments[0].end_ms == 1500
        with pytest.raises(AppError):
            await engine.recognize(pcm)
        with pytest.raises(AppError):
            await engine.transcribe(AudioRef(path), language="zh")
        with pytest.raises(ValueError):
            FunASRConfig(base_url=url, hotwords={" ": 2})
