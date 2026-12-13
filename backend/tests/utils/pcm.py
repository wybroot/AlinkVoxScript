"""Deterministic S16LE fixtures; markers live in PCM, not filenames/sidecars."""

import math
import random
import struct


def make_silence(ms: int) -> bytes:
    return b"\0\0" * (ms * 16)


def make_speech_like(ms: int, *, marker: int = 1000) -> bytes:
    randomizer = random.Random(42)
    samples = [
        round(
            8000 * math.sin(2 * math.pi * 220 * index / 16000)
            + randomizer.uniform(-500, 500)
        )
        for index in range(ms * 16)
    ]
    if samples:
        samples[0] = marker
    return struct.pack(f"<{len(samples)}h", *samples)
