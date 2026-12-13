from unittest.mock import Mock

import numpy as np
import pytest
from faster_whisper.vad import get_vad_model

from app.services.live.buffer import PCMBuffer, PCMFrame
from app.services.live.vad import (
    MAX_SEGMENT_SAMPLES,
    SileroDetector,
    StreamingSegmenter,
    VADUnavailable,
)
from tests.utils.pcm import make_speech_like


class LabelDetector:
    """Deterministic speech labels isolate timing rules from acoustic accuracy."""

    def predict(self, pcm):
        assert len(pcm) == 1024
        return 0.5 if pcm[:2] != b"\0\0" else 0.4999


def feed(data, buffer=None, segmenter=None, sizes=(320, 1280, 641, 7)):
    buffer = buffer or PCMBuffer()
    segmenter = segmenter or StreamingSegmenter(LabelDetector())
    cuts = []
    cursor = 0
    index = 0
    while cursor < len(data):
        size = sizes[index % len(sizes)]
        cuts.extend(segmenter.feed(buffer.append(data[cursor : cursor + size])))
        cursor += size
        index += 1
    return cuts, buffer, segmenter


def test_three_seconds_speech_then_silence_cuts_at_sample_time():
    data = b"\1\0" * 48000 + b"\0\0" * 9600
    cuts, ring, segmenter = feed(data)
    assert len(cuts) == segmenter.cut_count == 1
    cut = cuts[0]
    assert not cut.forced and cut.start_sample == cut.start_ms == 0
    assert 3500 <= cut.end_ms <= 3532
    assert cut.speech_samples >= 48000
    assert cut.pcm == ring.audio_between(cut.start_sample, cut.end_sample)
    assert len(cut.pcm) == (cut.end_sample - cut.start_sample) * 2


def test_twelve_seconds_speech_forces_exactly_one_bounded_cut():
    data = b"\1\0" * MAX_SEGMENT_SAMPLES
    cuts, _, segmenter = feed(data)
    assert len(cuts) == 1 and cuts[0].forced
    assert cuts[0].start_ms == 0 and cuts[0].end_ms == 12000
    assert cuts[0].pcm == data
    assert segmenter.buffered_samples == 0


def test_silence_cut_at_twelve_seconds_keeps_normal_cut_semantics():
    data = b"\1\0" * (359 * 512) + bytes(16 * 512 * 2)
    cuts, _, _ = feed(data)
    assert len(cuts) == 1 and cuts[0].end_ms == 12000
    assert not cuts[0].forced


def test_flush_tail_reaches_exact_500ms_silence_without_clock_padding():
    data = b"\1\0" * (32 * 512) + bytes(8000 * 2)
    cuts, ring, segmenter = feed(data)
    assert cuts == []
    assert segmenter.feed(ring.drain()) == []
    cuts = segmenter.flush()
    assert len(cuts) == 1 and cuts[0].end_ms == 1524
    assert cuts[0].pcm == data and not cuts[0].forced


def test_800ms_speech_does_not_cut_after_600ms_silence():
    cuts, _, segmenter = feed(b"\1\0" * 12800 + b"\0\0" * 9600)
    assert cuts == [] and segmenter.cut_count == 0
    # Closing a session may flush a short spoken tail; normal silence may not.
    tail = segmenter.flush()
    assert len(tail) == 1 and tail[0].speech_samples == 12800
    assert not tail[0].forced


def test_short_speech_cannot_make_an_unbounded_segment():
    cuts, _, segmenter = feed(b"\1\0" * 12800 + b"\0\0" * 200000)
    assert len(cuts) == 1 and cuts[0].forced and cuts[0].end_ms == 12000
    assert segmenter.buffered_samples == 0


def test_pure_silence_keeps_only_thirty_second_ring_and_never_emits():
    cuts, ring, segmenter = feed(bytes(16000 * 2 * 120), sizes=(64000,))
    assert cuts == [] and segmenter.flush() == []
    assert segmenter.last_cut is None and segmenter.buffered_samples == 0
    assert ring.start_sample == 16000 * 90
    assert len(ring.audio_between(ring.start_sample, ring.processed_samples)) == 960000


def test_frame_boundaries_do_not_change_cuts_and_timestamps_skip_leading_silence():
    data = bytes(16000 * 2) + b"\1\0" * 32000 + bytes(9600 * 2)
    irregular, _, _ = feed(data)
    aligned, _, _ = feed(data, sizes=(640,))
    assert irregular == aligned and len(aligned) == 1
    assert 992 <= aligned[0].start_ms <= 1024
    assert 3500 <= aligned[0].end_ms <= 3564


def test_many_forced_cuts_keep_absolute_clock_after_ring_eviction():
    cuts, ring, segmenter = feed(b"\1\0" * 16000 * 36, sizes=(64000,))
    assert [(cut.start_ms, cut.end_ms) for cut in cuts] == [
        (0, 12000),
        (12000, 24000),
        (24000, 36000),
    ]
    assert all(cut.forced for cut in cuts)
    assert segmenter.last_cut is cuts[-1] and segmenter.cut_count == 3
    assert ring.start_sample == 16000 * 6
    with pytest.raises(ValueError, match="outside retained"):
        ring.audio_between(0, 16000)
    assert (
        ring.audio_between(cuts[-1].start_sample, cuts[-1].end_sample) == cuts[-1].pcm
    )


def test_flush_drains_even_subframe_without_padding_audio_or_clock():
    ring = PCMBuffer()
    segmenter = StreamingSegmenter(LabelDetector())
    pcm = b"\1\0" * 319
    assert segmenter.feed(ring.append(pcm)) == []
    assert segmenter.feed(ring.drain()) == []
    cuts = segmenter.flush()
    assert len(cuts) == 1 and cuts[0].pcm == pcm
    assert cuts[0].start_sample == 0 and cuts[0].end_sample == 319
    assert segmenter.processed_samples == segmenter.received_samples == 319
    assert ring.processed_samples == ring.received_samples == 319
    assert ring.audio_between(0, 319) == pcm
    assert ring.drain() == [] and segmenter.flush() == []
    with pytest.raises(ValueError, match="already flushed"):
        segmenter.feed([])


def test_incomplete_sample_rejected_on_drain_and_ring_stays_bounded():
    ring = PCMBuffer()
    ring.append(b"\1")
    with pytest.raises(ValueError, match="Incomplete"):
        ring.drain()
    ring.append(b"\0")
    assert ring.drain()[0].pcm == b"\1\0"
    for _ in range(30):
        ring.append(bytes(32000))
    ring.append(bytes(318))
    ring.drain()
    assert len(ring.audio_between(ring.start_sample, ring.processed_samples)) == 960000


def test_segmenter_rejects_noncontiguous_and_odd_sample_frames():
    for frame in [PCMFrame(1, bytes(640)), PCMFrame(0, b"\0")]:
        with pytest.raises(ValueError, match="Non-contiguous"):
            StreamingSegmenter(LabelDetector()).feed([frame])


@pytest.mark.parametrize("probability", [float("nan"), float("inf"), -0.1, 1.01])
def test_invalid_detector_probability_is_not_speech_or_silence(probability):
    detector = Mock()
    detector.predict.return_value = probability
    with pytest.raises(VADUnavailable, match="Invalid VAD"):
        StreamingSegmenter(detector).feed([PCMFrame(0, bytes(1024))])


def test_bundled_silero_stream_matches_offline_recurrent_inference():
    pcm = make_speech_like(4096)
    audio = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
    # Upstream's batch helper zeros the final context view in-place. Supply a
    # disposable trailing window so all tested speech samples remain intact.
    expected = np.asarray(get_vad_model()(np.pad(audio, (0, 512)))).reshape(-1)[:-1]
    first, independent = SileroDetector(), SileroDetector()
    actual = [first.predict(pcm[i : i + 1024]) for i in range(0, len(pcm), 1024)]
    np.testing.assert_allclose(actual, expected, rtol=1e-4, atol=1e-6)
    assert independent.predict(pcm[:1024]) == actual[0]
    assert all(0 <= probability <= 1 for probability in actual)
    silence = SileroDetector()
    assert all(silence.predict(bytes(1024)) < 0.5 for _ in range(10))


def test_silero_missing_model_and_invalid_runtime_output_fail_closed(monkeypatch):
    detector = SileroDetector()
    with pytest.raises(ValueError, match="512"):
        detector.predict(bytes(640))
    for outputs in [
        (np.array([float("nan")]), np.zeros((1, 1, 128)), np.zeros((1, 1, 128))),
        (np.array([0.2]), np.zeros((2,)), np.zeros((1, 1, 128))),
    ]:
        detector._session = Mock()
        detector._session.run.return_value = outputs
        with pytest.raises(VADUnavailable):
            detector.predict(bytes(1024))
    detector._session = None

    def unavailable(_):
        raise RuntimeError("private-model-path")

    monkeypatch.setattr("app.services.live.vad.importlib.import_module", unavailable)
    with pytest.raises(VADUnavailable) as exc:
        detector.predict(bytes(1024))
    assert "private-model-path" not in str(exc.value)
