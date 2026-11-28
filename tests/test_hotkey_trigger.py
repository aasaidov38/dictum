from __future__ import annotations

from dictum.hotkey import Trigger


def make(mode: str = "auto", **kw):
    events: list[str] = []
    t = Trigger(
        mode=mode,
        on_start=lambda: events.append("start"),
        on_latch=lambda: events.append("latch"),
        on_stop=lambda: events.append("stop"),
        on_cancel=lambda: events.append("cancel"),
        **kw,
    )
    return t, events


def test_auto_hold_long():
    t, ev = make()
    t.press(0.0)
    assert t.state == "held"
    t.release(1.0)
    assert ev == ["start", "stop"] and t.state == "idle"


def test_auto_tap_then_second_press_latches():
    t, ev = make()
    t.press(0.0)
    t.release(0.1)
    assert t.state == "wait_tap" and ev == ["start"]
    t.press(0.3)
    assert t.state == "latched" and t.latched and ev == ["start", "latch"]
    t.release(0.35)
    assert ev == ["start", "latch"]
    t.press(5.0)
    assert ev == ["start", "latch", "stop"] and t.state == "idle"


def test_auto_tap_without_second_stops_on_tick():
    t, ev = make()
    t.press(0.0)
    t.release(0.1)
    t.tick(0.3)
    assert ev == ["start"]
    t.tick(0.1 + 0.45)
    assert ev == ["start", "stop"] and t.state == "idle"


def test_hold_mode_no_latch():
    t, ev = make("hold")
    t.press(0.0)
    t.release(0.05)  # даже короткий тап — просто стоп
    assert ev == ["start", "stop"]
    t.press(1.0)
    t.release(1.5)
    assert "latch" not in ev and t.state == "idle"


def test_toggle_press_press():
    t, ev = make("toggle")
    t.press(0.0)
    assert ev == ["start", "latch"] and t.latched
    t.release(0.1)
    assert ev == ["start", "latch"]
    t.press(2.0)
    assert ev == ["start", "latch", "stop"] and t.state == "idle"
    t.release(2.1)
    assert len(ev) == 3


def test_cancel_in_every_recording_state():
    t, ev = make()
    t.cancel()
    assert ev == []
    t.press(0.0)
    t.cancel()
    assert ev == ["start", "cancel"] and t.state == "idle"
    t.release(0.2)  # отпускание после отмены ничего не делает
    assert ev == ["start", "cancel"]
    t.press(1.0)
    t.release(1.1)
    t.cancel()  # wait_tap
    assert ev[-1] == "cancel" and t.state == "idle"
    t.press(2.0)
    t.release(2.1)
    t.press(2.2)
    t.cancel()  # latched
    assert ev[-1] == "cancel" and t.state == "idle"


def test_max_hold():
    t, ev = make(max_hold_s=10.0)
    t.press(0.0)
    t.tick(9.9)
    assert ev == ["start"]
    t.tick(10.0)
    assert ev == ["start", "stop"] and t.state == "idle"
    t.tick(11.0)
    assert ev == ["start", "stop"]


def test_max_hold_when_latched():
    t, ev = make(max_hold_s=10.0)
    t.press(0.0)
    t.release(0.1)
    t.press(0.2)
    t.release(0.3)
    t.tick(10.0)
    assert ev == ["start", "latch", "stop"]


def test_repeated_press_is_idempotent():
    t, ev = make()
    t.press(0.0)
    t.press(0.03)
    t.press(0.06)
    assert ev == ["start"]
    t.release(1.0)
    assert ev == ["start", "stop"]


def test_repeated_press_in_toggle_does_not_stop():
    t, ev = make("toggle")
    t.press(0.0)
    t.press(0.03)
    assert ev == ["start", "latch"]


def test_repeats_after_cancel_do_not_restart():
    t, ev = make()
    t.press(0.0)
    t.cancel()
    t.press(0.05)  # автоповтор, клавиша всё ещё зажата
    assert ev == ["start", "cancel"]
    t.release(0.5)
    t.press(0.6)
    assert ev == ["start", "cancel", "start"]


def test_tap_boundary():
    t, ev = make(tap_ms=350)
    t.press(0.0)
    t.release(0.35)  # ровно tap_ms — уже удержание
    assert ev == ["start", "stop"]
