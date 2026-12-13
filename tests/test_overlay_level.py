"""Полоски виджета показывают сигнал, а не рисуются по синусоиде.

Тест без Tk: история уровня — чистая логика, поэтому проверяется арифметикой.
Раньше высота полоски считалась как abs(sin(i * 0.42 + время * 5)) и не
зависела от микрофона: виджет «дышал» в тишине и не попадал в голос.
"""
from __future__ import annotations

from dictum.ui import overlay as ov


def _heights(trace, full=20.0, minimum=3.0):
    return trace.heights(full, minimum)


def test_silence_keeps_bars_minimal():
    trace = ov.LevelTrace(20)
    for _ in range(40):
        trace.push(0.0)
    heights = _heights(trace)
    assert len(heights) == 20
    assert all(abs(h - 3.0) < 1e-6 for h in heights), heights


def test_speech_raises_bars_to_full_height():
    trace = ov.LevelTrace(20)
    for _ in range(20):
        trace.push(0.8)
    heights = _heights(trace)
    assert max(heights) > 18.0
    assert min(heights) > 15.0


def test_history_keeps_order_old_left_new_right():
    trace = ov.LevelTrace(4)
    trace.push(0.0)
    trace.push(0.5)
    trace.push(0.9)
    trace.push(0.2)
    heights = _heights(trace, full=10.0, minimum=0.0)
    # Новые значения справа: 0.9 стоит левее 0.2, а первая полоска — самая старая.
    assert heights[3] < heights[2]
    assert heights[0] < heights[1]


def test_peak_decays_so_bars_come_back_down():
    trace = ov.LevelTrace(6)
    for _ in range(30):
        trace.push(1.0)
    loud = max(_heights(trace))
    for _ in range(400):
        trace.push(0.0)
    quiet = max(_heights(trace))
    assert loud > 15.0
    assert quiet < 5.0, (loud, quiet)


def test_bars_depend_on_signal_not_on_index():
    """Одинаковый сигнал должен давать одинаковые полоски по всей ленте."""
    trace = ov.LevelTrace(12)
    for _ in range(12):
        trace.push(0.5)
    heights = _heights(trace)
    assert max(heights) - min(heights) < 0.5, heights


def test_clear_returns_to_silence():
    trace = ov.LevelTrace(8)
    for _ in range(8):
        trace.push(1.0)
    trace.clear()
    assert max(_heights(trace)) < 3.5
    assert trace.peak == 0.0


def test_level_outside_range_is_clamped():
    trace = ov.LevelTrace(4)
    trace.push(7.5)
    trace.push(-3.0)
    assert all(0.0 <= v <= 1.0 for v in trace.values)
