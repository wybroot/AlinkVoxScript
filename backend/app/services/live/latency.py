"""Per-session monotonic timing. No text, device clock or audio in metrics."""

from bisect import bisect_left
from collections import deque
from math import ceil

from app.services.live.buffer import FRAME_SAMPLES


def percentiles(values: list[float]) -> dict[str, float | int]:
    if not values:
        return {"count": 0}
    ordered = sorted(values)
    return {
        "count": len(values),
        **{
            f"p{p}_ms": round(ordered[ceil(len(values) * p / 100) - 1], 1)
            for p in (50, 95)
        },
    }


class LiveLatency:
    def __init__(self) -> None:
        # Eight queued finals plus one in flight, up to 15s each.
        self.frames: deque[tuple[int, float]] = deque(maxlen=7500)
        self.values: dict[str, list[float]] = {
            kind + edge: []
            for kind in ("seg_partial", "seg_final")
            for edge in ("_first", "_last")
        }
        self.missed = 0

    def received(self, samples: int, at: float) -> None:
        previous = self.frames[-1][0] if self.frames else 0
        if samples <= previous:
            return
        if previous % FRAME_SAMPLES:
            self.frames.pop()
        for end in range(
            (previous // FRAME_SAMPLES + 1) * FRAME_SAMPLES, samples, FRAME_SAMPLES
        ):
            self.frames.append((end, at))
        self.frames.append((samples, at))

    def broadcast(self, kind: str, start_ms: int, end_ms: int, at: float) -> None:
        for edge, target in (("_first", start_ms * 16 + 1), ("_last", end_ms * 16)):
            index = bisect_left(self.frames, (target,))
            if (
                index == len(self.frames)
                or self.frames[index][0] - target >= FRAME_SAMPLES
            ):
                self.missed += 1
                continue
            self.values[kind + edge].append((at - self.frames[index][1]) * 1000)

    def summary(self) -> dict[str, object]:
        return {
            "missed": self.missed,
            **{k: percentiles(v) for k, v in self.values.items()},
        }
