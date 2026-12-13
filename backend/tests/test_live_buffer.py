import pytest

from app.services.live.buffer import MAX_MESSAGE_BYTES, PCMBuffer


def test_irregular_network_chunks_preserve_every_sample_and_bound_carry():
    source = bytes(range(256)) * 1001
    buffer = PCMBuffer()
    frames = []
    cursor = 0
    for size in [1, 319, 1280, 643, 65536, 7, 65536, 17, 65536, 56718]:
        chunk = source[cursor : cursor + size]
        frames.extend(buffer.append(chunk))
        cursor += len(chunk)
        assert buffer.pending_bytes < 640
    while cursor < len(source):
        chunk = source[cursor : cursor + 999]
        frames.extend(buffer.append(chunk))
        cursor += len(chunk)
    complete = len(source) // 640 * 640
    assert b"".join(frame.pcm for frame in frames) == source[:complete]
    assert [f.start_sample for f in frames] == list(range(0, complete // 2, 320))
    assert buffer.received_samples == len(source) // 2
    assert buffer.processed_samples == complete // 2
    assert buffer.audio_between(10, 300) == source[20:600]


def test_thirty_second_ring_evicts_old_audio_without_resetting_clock():
    buffer = PCMBuffer()
    for second in range(40):
        buffer.append(second.to_bytes(2, "little") * 16000)
    assert buffer.received_samples == buffer.processed_samples == 640000
    assert buffer.start_sample == 160000
    assert buffer.audio_between(160000, 176000) == b"\x0a\0" * 16000
    assert (
        len(buffer.audio_between(buffer.start_sample, buffer.processed_samples))
        == 960000
    )
    for start, end in [(0, 1), (160000, 640001), (160001, 160000), (-1, 0)]:
        with pytest.raises(ValueError, match="outside retained"):
            buffer.audio_between(start, end)
    with pytest.raises(ValueError, match="too large"):
        buffer.append(b"\0" * (MAX_MESSAGE_BYTES + 1))
    assert buffer.processed_samples == 640000
