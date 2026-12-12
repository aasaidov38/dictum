"""Проверка микрофона: вердикты и отчёт без звуковой карты."""
from __future__ import annotations

import numpy as np
import pytest

from dictum import mictest


def _tone(amplitude: float, seconds: float = 1.0, sr: int = 16000) -> np.ndarray:
    t = np.arange(int(sr * seconds), dtype=np.float32) / sr
    return (amplitude * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def test_silence_is_reported_as_silent():
    report = mictest.analyze(np.zeros(16000, dtype=np.float32), 16000)
    assert report.verdict == "silent"
    assert "микрофон молчит" in report.headline().lower()
    assert "другой микрофон" in report.headline().lower()


def test_normal_speech_level_is_ok():
    # Амплитуда 0.1 — это пик около -20 дБ, средний около -23 дБ: речь у микрофона.
    report = mictest.analyze(_tone(0.1), 16000)
    assert report.verdict == "ok"
    assert report.ok is True
    assert report.headline() == "Уровень в норме"


def test_quiet_signal_is_quiet():
    # Редкие громкие щелчки при тишине между ними: пик выше порога молчания,
    # средний уровень ниже порога «слишком тихо».
    samples = np.zeros(16000, dtype=np.float32)
    samples[::200] = 0.05
    report = mictest.analyze(samples, 16000)
    assert report.verdict == "quiet"
    assert "тихо" in report.headline().lower()


def test_overload_is_loud():
    report = mictest.analyze(_tone(1.0), 16000)
    assert report.verdict == "loud"
    assert "перегрузка" in report.headline().lower()


def test_report_keeps_duration_and_rate():
    report = mictest.analyze(_tone(0.1, seconds=2.0), 16000)
    assert report.seconds == pytest.approx(2.0, abs=0.01)
    assert report.sample_rate == 16000
    assert any("2.0 с" in line for line in report.details())


def test_xruns_are_explained():
    report = mictest.analyze(_tone(0.1), 16000, xruns=7)
    assert report.xruns == 7
    assert any("Пропуски звука: 7" in line for line in report.details())


def test_attach_text_does_not_mutate_source():
    report = mictest.analyze(_tone(0.1), 16000)
    with_text = mictest.attach_text(report, "  привет мир  ")
    assert report.text == ""
    assert with_text.text == "привет мир"
    assert with_text.verdict == report.verdict
    assert any("привет мир" in line for line in with_text.details())


def test_empty_audio_does_not_crash():
    report = mictest.analyze(np.zeros(0, dtype=np.float32), 0)
    assert report.verdict == "silent"
    assert report.seconds == 0.0


def test_run_uses_record_callable_and_reports_levels():
    levels: list[float] = []

    def record(seconds, on_level):
        on_level(0.4)
        on_level(0.8)
        return _tone(0.1), 16000, 0

    report = mictest.run(record, seconds=1.0, on_level=levels.append)
    assert report.verdict == "ok"
    assert levels == [0.4, 0.8]


def test_run_turns_recording_error_into_report():
    def record(seconds, on_level):
        raise RuntimeError("нет устройства")

    report = mictest.run(record, seconds=1.0)
    assert report.verdict == "error"
    assert "нет устройства" in report.error
    assert "Запись не удалась" in report.headline()


def test_as_dict_has_documented_keys():
    data = mictest.analyze(_tone(0.1), 16000).as_dict()
    assert data["verdict"] == "ok"
    assert set(data) == {"verdict", "ok", "seconds", "sample_rate", "level_db",
                         "peak_db", "xruns", "text", "error"}
