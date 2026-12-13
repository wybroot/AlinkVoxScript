import asyncio
import json
import unittest

from capture import CaptureError, capture, produce, stream
from devices import command, parse_devices
from websockets.asyncio.server import serve


class AgentTests(unittest.IsolatedAsyncioTestCase):
    async def test_bounded_buffer(self):
        finished = asyncio.Event()

        class Buffer(asyncio.Queue):
            async def put(self, item):
                if item == b"":
                    finished.set()
                await super().put(item)

        queue = Buffer(maxsize=20)
        task = asyncio.create_task(produce(command("lavfi", "sine=duration=4"), queue))
        try:
            async with asyncio.timeout(3):
                await finished.wait()
                self.assertEqual(queue.qsize(), 20)
                frames = []
                while frame := await queue.get():
                    frames.append(frame)
                self.assertEqual(sum(map(len, frames)), 64000)
                await task
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_timeout(self):
        async def stall(ws):
            await ws.wait_closed()

        async with serve(stall, "127.0.0.1", 0, subprotocols=["pcm.v1"]) as server:
            url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
            with self.assertRaisesRegex(CaptureError, "重连宽限"):
                await stream(url, "x" * 48, asyncio.Queue(), 0.15)

    def test_inputs(self):
        self.assertEqual(
            parse_devices("alsa", "  null [empty]\n  hw:1,0 [USB]\n"), ["hw:1,0"]
        )
        self.assertEqual(
            parse_devices("dshow", '[dshow] "Cam" (video)\n[dshow] "Mix" (audio)'),
            ["Mix"],
        )
        self.assertIn("audio=Mix", command("dshow", "Mix"))

    async def test_reconnect_and_heartbeat(self):
        frames = []
        connections = []

        async def receive(ws):
            await ws.send('{"type":"state","status":"live"}')
            connections.append(json.loads(await ws.recv())["source_type"])
            if len(connections) == 1:
                await ws.close(1012)
                return
            await ws.send('{"type":"ping"}')
            async for msg in ws:
                if isinstance(msg, bytes):
                    frames.append(msg)
                elif json.loads(msg)["type"] == "pong":
                    await ws.send('{"type":"state","status":"ending"}')
                    return

        async with serve(receive, "127.0.0.1", 0, subprotocols=["pcm.v1"]) as server:
            url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
            args = command("lavfi", "sine=frequency=440")
            args.insert(1, "-re")
            await asyncio.wait_for(capture(url, "x" * 48, args, 4), 8)
        self.assertEqual(connections, ["agent", "agent"])
        self.assertTrue(frames and all(len(f) == 3200 for f in frames))

    async def test_rejected(self):
        async def reject(ws):
            await ws.send('{"type":"error","code":"UNAUTHORIZED"}')

        async with serve(reject, "127.0.0.1", 0, subprotocols=["pcm.v1"]) as server:
            url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
            with self.assertRaisesRegex(CaptureError, "令牌"):
                await stream(url, "x" * 48, asyncio.Queue(), 2)


if __name__ == "__main__":
    unittest.main()
