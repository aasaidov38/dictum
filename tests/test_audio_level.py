"""Нормировка уровня для индикатора: без звуковой карты, через callback.

Уровень — не громкость «в вакууме», а положение между шумовым полом микрофона
и пиком речи. Поэтому тихая гарнитура (речь около -46 дБ) и громкая (около
-20 дБ) дают похожую полоску, а настоящая тишина остаётся нулём.
"""
from __future__ import annotations

import numpy as np

from dictum import audio

BLOCK = 1024


def _feed(recorder, amplitude: float, blocks: int) -> list[float]:
    """Кормит запись блоками постоянной амплитуды и возвращает уровни."""
    levels = []
    samples = np.full(BLOCK, amplitude, dtype=np.float32)
    for _ in range(blocks):
        recorder._callback(samples.reshape(-1, 1), BLOCK, None, None)
        levels.append(recorder.level)
    return levels


def _recorder() -> audio.Recorder:
    recorder = audio.Recorder()
    recorder._active = True
    return recorder


def test_silence_stays_at_zero():
    recorder = _recorder()
    levels = _feed(recorder, 0.0, 60)
    assert max(levels) < 0.05, max(levels)
    assert levels[-1] == 0.0


def test_normal_speech_gives_visible_level():
    recorder = _recorder()
    _feed(recorder, 0.001, 40)          # тишина комнаты
    levels = _feed(recorder, 0.05, 30)  # около -26 дБ — обычная речь
    assert max(levels) > 0.6, max(levels)


def test_quiet_microphone_is_still_visible():
    """Тихая гарнитура: речь около -46 дБ не должна выглядеть как молчание."""
    recorder = _recorder()
    _feed(recorder, 0.0005, 40)          # шумовой пол около -66 дБ
    levels = _feed(recorder, 0.005, 40)  # речь около -46 дБ
    assert max(levels) > 0.5, max(levels)


def test_loud_microphone_does_not_peg_everything_at_max():
    recorder = _recorder()
    _feed(recorder, 0.001, 20)
    levels = _feed(recorder, 0.3, 40)
    assert max(levels) > 0.6
    assert max(levels) <= 1.0


def test_speech_after_pause_rises_again():
    """Пауза между фразами не должна «съедать» пол: вторая фраза видна так же."""
    recorder = _recorder()
    _feed(recorder, 0.001, 20)
    first = max(_feed(recorder, 0.05, 20))
    _feed(recorder, 0.001, 30)
    second = max(_feed(recorder, 0.05, 20))
    assert first > 0.6, first
    assert second > 0.6, second


def test_level_is_reset_after_stop():
    recorder = _recorder()
    _feed(recorder, 0.3, 10)
    assert recorder.level > 0.0
    recorder._active = False
    assert recorder.level == 0.0
