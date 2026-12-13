import pytest

from app.services.asr.base import ASRSegment
from app.services.diarization import align


@pytest.mark.parametrize(
    "turns,expected",
    [
        ([], None),
        ([(0, 500, "a"), (500, 1000, "b")], None),
        ([(0, 400, "a"), (200, 500, "a")], None),
        ([(0, 300, "a"), (400, 601, "a")], "speaker_1"),
        ([(0, 800, "a"), (200, 1000, "b")], None),
        ([(0, 600, "a"), (250, 1000, "b")], "speaker_2"),
    ],
)
def test_majority(turns, expected):
    segment = ASRSegment(start_ms=0, end_ms=1000, text="test")
    assert align((segment,), turns) == [expected]


async def test_offline_subprocess(tmp_path, monkeypatch):
    import sys
    from types import SimpleNamespace

    from app.core.errors import AppError
    from app.services.diarization import detect

    settings = SimpleNamespace(
        whisper_model_dir=tmp_path, pyannote_python=sys.executable, asr_device="cpu"
    )
    models = tmp_path / "pyannote"
    models.mkdir()
    (models / "config.yaml").touch()
    (models / "__init__.py").touch()
    (tmp_path / "torch.py").write_text("device = str")
    (models / "audio.py").write_text("""
import os
from types import SimpleNamespace
class Pipeline:
    @classmethod
    def from_pretrained(cls,path):
        assert os.environ['HF_HUB_OFFLINE']=='1'
        return cls()
    def to(self,device):
        assert device=='cpu'
    def __call__(self,wav):
        assert wav.endswith('.wav')
        return self
    def itertracks(self,yield_label):
        yield SimpleNamespace(start=0.012,end=0.876),None,'SPEAKER_00'
""")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    assert await detect(settings, tmp_path / "input.wav") == [(12, 876, "SPEAKER_00")]
    settings.pyannote_python = tmp_path / "missing"
    with pytest.raises(AppError):
        await detect(settings, tmp_path / "input.wav")
