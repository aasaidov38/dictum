import numpy as np
import pytest

from dictum import audio, daemon
from dictum.stt import Transcript


def _tone(sr: int, *, amplitude: float = 0.2, freq: int = 500) -> np.ndarray:
    t = np.arange(sr // 2) / sr
    return (amplitude * np.sin(2 * np.pi * freq * t)).astype(np.float32)


@pytest.mark.parametrize("sr", [44100, 48000])
def test_for_asr_keeps_duration_at_16k(sr):
    clip = audio.Clip(_tone(sr), sr)
    samples = audio.for_asr(clip)
    assert samples.dtype == np.float32
    assert len(samples) == 8000
    assert len(samples) / 16000 * 1000 == clip.duration_ms
    freq_bin = np.argmax(np.abs(np.fft.rfft(samples)))
    assert freq_bin * 16000 / len(samples) == 500


def test_prepare_keeps_quiet_speech_and_trims_silence():
    sr = 16000
    quiet = _tone(sr, amplitude=0.02)
    silence = np.zeros(sr // 2, dtype=np.float32)
    clip = audio.Clip(np.concatenate([silence, quiet, silence]), sr)
    prepared = audio.prepare(clip, normalize=False)
    assert len(quiet) <= len(prepared) < len(clip.samples)
    assert np.max(np.abs(prepared)) == pytest.approx(0.02)
    assert audio.prepare(audio.Clip(silence, sr)).size == 0


def test_prepare_caps_gain_at_ten():
    clip = audio.Clip(_tone(16000, amplitude=0.02), 16000)
    unnormalized = audio.prepare(clip, normalize=False)
    np.testing.assert_allclose(audio.prepare(clip), unnormalized * 10)


def test_process_clip_sends_16k_to_engine(monkeypatch):
    class StubEngine:
        def transcribe(self, samples, sample_rate):
            assert sample_rate == 16000
            assert len(samples) == 8000
            return Transcript(text="Проверка.", engine="stub", audio_ms=500)

    monkeypatch.setattr(daemon, "build_engine", lambda cfg: StubEngine())
    service = daemon.DictationDaemon({"cleanup": {"enabled": False}}, dry=True)
    assert service.process_clip(audio.Clip(_tone(48000), 48000)) == "Проверка."
