"""Stream a local FFmpeg input to an existing AlinkVoxScript session."""

import argparse
import asyncio
import getpass
import json
import os
import re
import sys
from time import monotonic
from urllib.parse import urlsplit
from uuid import UUID

from devices import command, devices
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake

FRAME = 3200  # 100 ms, mono s16le at 16 kHz


class CaptureError(Exception):
    pass


async def produce(args: list[str], queue: asyncio.Queue[bytes]) -> None:
    process = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
    )
    assert process.stdout
    try:
        while True:
            try:
                frame = await process.stdout.readexactly(FRAME)
            except asyncio.IncompleteReadError as err:
                if await process.wait():
                    raise CaptureError("采集设备中断，请检查连接和权限") from None
                if err.partial:
                    await queue.put(err.partial)
                await queue.put(b"")
                return
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(frame)
    finally:
        if process.returncode is None:
            process.kill()
            await process.communicate()


async def control(ws: ClientConnection) -> None:
    while True:
        event = json.loads(await ws.recv())
        if event["type"] == "ping":
            await ws.send('{"type":"pong"}')
        elif event["type"] == "state" and event["status"] != "live":
            return
        elif event["type"] == "error":
            if event.get("code") == "CAPTURE_HEARTBEAT_TIMEOUT":
                raise OSError
            raise CaptureError("采集被拒绝，请核对会话、令牌和占用状态")


async def send(ws: ClientConnection, queue: asyncio.Queue[bytes]) -> None:
    while frame := await queue.get():
        await ws.send(frame)
    await ws.send('{"type":"stop"}')


async def transfer(ws: ClientConnection, queue: asyncio.Queue[bytes]) -> None:
    reader = asyncio.create_task(control(ws))
    writer = asyncio.create_task(send(ws, queue))
    try:
        done, _ = await asyncio.wait(
            [reader, writer], return_when=asyncio.FIRST_COMPLETED
        )
        for task in done:
            task.result()
        if writer in done:
            await asyncio.wait_for(reader, 10)
    finally:
        reader.cancel()
        writer.cancel()
        await asyncio.gather(reader, writer, return_exceptions=True)


async def stream(
    url: str, token: str, queue: asyncio.Queue[bytes], grace: float
) -> None:
    deadline = monotonic() + grace
    while (remaining := deadline - monotonic()) > 0:
        try:
            async with connect(
                url,
                subprotocols=["pcm.v1", "capture." + token],
                compression=None,
                proxy=None,
                open_timeout=min(5, remaining),
                close_timeout=1,
                ping_interval=5,
                ping_timeout=5,
            ) as ws:
                hello = json.loads(
                    await asyncio.wait_for(
                        ws.recv(), min(5, max(0, deadline - monotonic()))
                    )
                )
                if hello.get("status") != "live":
                    raise CaptureError("会话不可采集，请核对令牌与会话状态")
                await ws.send(
                    json.dumps(
                        dict(
                            type="start",
                            source_type="agent",
                            sample_rate=16000,
                            channels=1,
                            format="s16le",
                            device_name="FFmpeg",
                        )
                    )
                )
                print("采集已连接", file=sys.stderr)
                try:
                    await transfer(ws, queue)
                    return
                finally:
                    deadline = monotonic() + grace
        except ConnectionClosed as exc:
            if exc.rcvd and exc.rcvd.code in (4001, 4009, 4010, 4011):
                raise CaptureError("采集连接已失效") from None
        except (OSError, InvalidHandshake):
            pass
        print("连接中断，正在重连，仅保留最近 2 秒音频", file=sys.stderr)
        await asyncio.sleep(min(1, max(0, deadline - monotonic())))
    raise CaptureError("超过重连宽限，已丢弃缓冲并停止采集")


async def capture(url: str, token: str, args: list[str], grace: float = 30) -> None:
    queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=20)
    audio = asyncio.create_task(produce(args, queue))
    channel = asyncio.create_task(stream(url, token, queue, grace))
    try:
        done, _ = await asyncio.wait(
            [audio, channel], return_when=asyncio.FIRST_COMPLETED
        )
        if audio in done:
            audio.result()
        await channel
    finally:
        audio.cancel()
        channel.cancel()
        await asyncio.gather(audio, channel, return_exceptions=True)


def main() -> None:
    parser = argparse.ArgumentParser(prog="agent")
    parser.add_argument("--list-devices", action="store_true")
    parser.add_argument("--server", default=os.getenv("VOX_SERVER"))
    parser.add_argument("--session", type=UUID)
    parser.add_argument("--device", type=int)
    parser.add_argument("--token")
    parser.add_argument("--grace", type=int, default=30)
    options = parser.parse_args()
    driver, names = devices()
    if options.list_devices:
        if not names:
            print("未发现输入设备", file=sys.stderr)
        for index, name in enumerate(names):
            print(index, name)
        return
    if not options.session or not options.server or options.device is None:
        parser.error("请指定 --server、--session 和 --device")
    if not 0 <= options.device < len(names) or not 1 <= options.grace <= 300:
        parser.error("设备编号或重连宽限无效")
    server = urlsplit(options.server)
    if (
        server.scheme not in {"ws", "wss", "http", "https"}
        or not server.hostname
        or server.username
        or server.query
        or server.fragment
    ):
        parser.error("服务器地址无效")
    scheme = "wss" if server.scheme in {"wss", "https"} else "ws"
    url = f"{scheme}://{server.netloc}{server.path.rstrip('/')}/ws/capture/{options.session}"
    token = (
        options.token
        or os.environ.pop("VOX_CAPTURE_TOKEN", None)
        or getpass.getpass("采集令牌：")
    )
    if not re.fullmatch(r"[a-zA-Z0-9_-]{40,128}", token):
        parser.error("采集令牌格式错误")
    asyncio.run(
        capture(url, token, command(driver, names[options.device]), options.grace)
    )


if __name__ == "__main__":
    try:
        main()
    except CaptureError as exc:
        sys.exit(str(exc))
    except (OSError, ValueError):
        sys.exit("请检查 FFmpeg、输入设备和服务器配置")
    except KeyboardInterrupt:
        sys.exit(130)
