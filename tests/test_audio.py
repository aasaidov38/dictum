"""Проверки звукового слоя: без микрофона, на синтетических сигналах."""
from __future__ import annotations

import math

import numpy as np
import pytest

from dictum import audio


def tone(seconds: float, sr: int, freq: float = 440.0, amp: float = 0.5) -> np.ndarray:
    t = np.arange(int(seconds * sr), dtype=np.float32) / sr
    return (amp * np.sin(2 * math.pi * freq * t)).astype(np.float32)


def silence(seconds: float, sr: int) -> np.ndarray:
    return np.zeros(int(seconds * sr), dtype=np.float32)


def test_resample_integer_factor_keeps_duration():
    x = tone(1.0, 48000)
    y = audio._resample(x, 48000, 16000)
    assert abs(len(y) - 16000) <= 2
    assert np.max(np.abs(y)) > 0.2  # сигнал не выродился в шум нулевой амплитуды


def test_resample_non_integer_factor_keeps_duration():
    x = tone(0.75, 44100)
    y = audio._resample(x, 44100, 16000)
    assert abs(len(y) - 12000) <= 2


def test_resample_noop_for_same_rate():
    x = tone(0.1, 16000)
    assert audio._resample(x, 16000, 16000) is x


def test_trim_silence_cuts_both_ends_but_keeps_speech():
    sr = 16000
    x = np.concatenate([silence(0.5, sr), tone(0.4, sr), silence(0.5, sr)])
    trimmed = audio.trim_silence(x, sr)
    duration = len(trimmed) / sr
    assert 0.3 < duration < 0.75, duration  # речь на месте, тишина срезана
    assert np.max(np.abs(trimmed)) > 0.4


def test_trim_silence_on_pure_silence_returns_nothing():
    src = audio.Clip(samples=silence(2.0, 16000), sample_rate=16000)
    assert len(audio.prepare(src)) == 0


def test_prepare_lifts_quiet_recording():
    """Тихая запись подтягивается, но не бесконечно: усиление ограничено 10×.

    Без ограничения хрип микрофона с пиком 0,002 разгоняется в 350 раз и
    распознаватель слышит шум вместо речи.
    """
    sr = 16000
    quiet = tone(0.5, sr, amp=0.02)
    src = audio.Clip(samples=quiet, sample_rate=sr)
    out = audio.prepare(src)
    peak = float(np.max(np.abs(out)))
    assert 0.15 <= peak <= 0.25, peak          # ровно 10× от 0,02
    assert peak / 0.02 <= 10.5                 # усиление не превышает предел


def test_prepare_removes_constant_offset():
    sr = 16000
    x = tone(0.5, sr, amp=0.2) + 0.3
    out = audio.prepare(audio.Clip(samples=x.astype(np.float32), sample_rate=sr))
    assert abs(float(np.mean(out))) < 0.02


def test_wav_roundtrip(tmp_path):
    sr = 44100
    x = tone(0.2, sr, amp=0.4)
    path = audio.save_wav(tmp_path / "a.wav", x, sr)
    y, sr2 = audio.load_wav(path)
    assert sr2 == sr
    assert len(y) == len(x)
    assert np.max(np.abs(y - x)) < 0.001


def test_clip_reports_duration_and_peak():
    clip = audio.Clip(samples=np.full(16000, 0.5, dtype=np.float32), sample_rate=16000)
    assert clip.duration_ms == 1000.0
    assert clip.peak == pytest.approx(0.5)


def test_to_16k_from_48k():
    clip = audio.Clip(samples=tone(0.5, 48000), sample_rate=48000)
    assert abs(len(clip.to_16k()) - 8000) <= 2


def test_rms_db_of_silence_is_very_low():
    assert audio.rms_db(np.zeros(100, dtype=np.float32)) < -100


def test_list_input_devices_returns_entries_or_empty():
    # На машине без микрофона список пуст — это не ошибка.
    devices = audio.list_input_devices()
    assert isinstance(devices, list)
    for dev in devices:
        assert {"index", "name", "rate", "channels"} <= set(dev)

def test_describe_error_names_the_next_step():
    import pytest as _pytest
    from dictum.audio import describe_error

    busy = describe_error(OSError("Error opening InputStream: Device unavailable [-9985]"))
    assert "занят" in busy.lower()
    missing = describe_error(ValueError("Invalid device: -1"))
    assert "не найден" in missing.lower()
    denied = describe_error(OSError("Unanticipated host error"))
    assert "доступ" in denied.lower() or "конфиденциальность" in denied.lower()
    generic = describe_error(RuntimeError("что-то пошло не так"))
    assert "не удалось открыть микрофон" in generic.lower()
    for text in (busy, missing, denied, generic):
        assert "error" not in text.lower()
