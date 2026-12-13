"""Bounded S16LE/16 kHz mono buffer; sample counts are the only audio clock."""

from dataclasses import dataclass

SAMPLE_RATE = 16000
FRAME_SAMPLES = 320
FRAME_BYTES = FRAME_SAMPLES * 2
RING_SAMPLES = SAMPLE_RATE * 30
MAX_MESSAGE_BYTES = 65536


@dataclass(frozen=True)
class PCMFrame:
    start_sample: int
    pcm: bytes


class PCMBuffer:
    def __init__(self) -> None:
        self._pending = bytearray()
        self._ring = bytearray()
        self.received_bytes = 0
        self.processed_samples = 0

    @property
    def received_samples(self) -> int:
        return self.received_bytes // 2

    @property
    def pending_bytes(self) -> int:
        return len(self._pending)

    @property
    def start_sample(self) -> int:
        return self.processed_samples - len(self._ring) // 2

    def append(self, data: bytes) -> list[PCMFrame]:
        if len(data) > MAX_MESSAGE_BYTES:
            raise ValueError("PCM message too large")
        self.received_bytes += len(data)
        self._pending.extend(data)
        complete = len(self._pending) // FRAME_BYTES * FRAME_BYTES
        frames = [
            PCMFrame(
                self.processed_samples + offset // 2,
                bytes(self._pending[offset : offset + FRAME_BYTES]),
            )
            for offset in range(0, complete, FRAME_BYTES)
        ]
        self._ring.extend(self._pending[:complete])
        del self._pending[:complete]
        if len(self._ring) > RING_SAMPLES * 2:
            del self._ring[: len(self._ring) - RING_SAMPLES * 2]
        self.processed_samples += complete // 2
        return frames

    def audio_between(self, start: int, end: int) -> bytes:
        if not self.start_sample <= start <= end <= self.processed_samples:
            raise ValueError("Audio outside retained ring")
        return bytes(
            self._ring[(start - self.start_sample) * 2 : (end - self.start_sample) * 2]
        )

    def drain(self) -> list[PCMFrame]:
        """Give a final short, sample-aligned frame to M2-7's tail flush."""
        if self.received_bytes % 2:
            raise ValueError("Incomplete S16LE sample")
        if not self._pending:
            return []
        frame = PCMFrame(self.processed_samples, bytes(self._pending))
        self._ring.extend(self._pending)
        self.processed_samples += len(self._pending) // 2
        self._pending.clear()
        if len(self._ring) > RING_SAMPLES * 2:
            del self._ring[: len(self._ring) - RING_SAMPLES * 2]
        return [frame]
