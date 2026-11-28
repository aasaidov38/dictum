"""Проверки горячей клавиши, вставки и определения активного приложения."""
from __future__ import annotations

import pytest

from dictum import config as cfg_mod
from dictum import daemon, insert
from dictum.hotkey import HotkeyListener, HotkeySpec


# --- разбор горячей комбинации -------------------------------------------

@pytest.mark.parametrize(
    "spec,expected",
    [
        ("ctrl_r", ("ctrl_r",)),
        ("ctrl+shift", ("ctrl_l", "shift_l")),
        ("ALT+R", ("alt_l", "r")),
        ("f8", ("f8",)),
        ("ctrl_r+space", ("ctrl_r", "space")),
    ],
)
def test_parse_hotkey(spec, expected):
    assert HotkeySpec.parse(spec).keys == expected


@pytest.mark.parametrize("spec", ["", "несуществующая", "ctrl+nokey"])
def test_parse_hotkey_rejects_unknown(spec):
    with pytest.raises(ValueError):
        HotkeySpec.parse(spec)


def test_parse_keeps_mode_and_timeout():
    spec = HotkeySpec.parse("f9", mode="toggle", max_hold_s=15)
    assert spec.mode == "toggle"
    assert spec.max_hold_s == 15


# --- имена клавиш в терминах pynput --------------------------------------

def test_key_names_are_canonical():
    from pynput import keyboard

    assert HotkeyListener._name(keyboard.Key.ctrl_l) == "ctrl_l"
    assert HotkeyListener._name(keyboard.Key.ctrl_r) == "ctrl_r"
    assert HotkeyListener._name(keyboard.Key.ctrl) == "ctrl_l"
    assert HotkeyListener._name(keyboard.Key.alt_l) == "alt_l"
    assert HotkeyListener._name(keyboard.Key.f8) == "f8"
    assert HotkeyListener._name(keyboard.KeyCode.from_char("Ы")) == "ы"


def test_hold_triggers_once_and_releases():
    events: list[str] = []
    spec = HotkeySpec.parse("ctrl_r")
    listener = HotkeyListener(spec, lambda: events.append("start"), lambda: events.append("stop"))
    from pynput import keyboard

    listener._press(keyboard.Key.ctrl_r)
    listener._press(keyboard.Key.ctrl_r)  # автоповтор клавиши не должен запускать заново
    listener._release(keyboard.Key.ctrl_r)
    assert events == ["start", "stop"]


def test_escape_cancels_recording():
    events: list[str] = []
    spec = HotkeySpec.parse("ctrl_r")
    listener = HotkeyListener(
        spec, lambda: events.append("start"), lambda: events.append("stop"), lambda: events.append("cancel")
    )
    from pynput import keyboard

    listener._press(keyboard.Key.ctrl_r)
    listener._press(keyboard.Key.esc)
    listener._release(keyboard.Key.ctrl_r)
    assert events == ["start", "cancel"]


def test_toggle_mode_alternates():
    events: list[str] = []
    spec = HotkeySpec.parse("f8", mode="toggle")
    listener = HotkeyListener(
        spec, lambda: events.append("start"), lambda: events.append("stop"), None
    )
    from pynput import keyboard

    for _ in range(2):
        listener._press(keyboard.Key.f8)
        listener._release(keyboard.Key.f8)
    assert events == ["start", "stop"]


def test_max_hold_guard_stops_stuck_recording():
    events: list[str] = []
    spec = HotkeySpec.parse("ctrl_r", max_hold_s=0.0)
    listener = HotkeyListener(spec, lambda: events.append("start"), lambda: events.append("stop"))
    from pynput import keyboard

    listener._press(keyboard.Key.ctrl_r)
    listener.poll()  # таймаут нулевой — сторож обязан оборвать запись
    assert events == ["start", "stop"]


# --- вставка --------------------------------------------------------------

def test_insert_empty_text_is_noop():
    assert insert.insert_text("") is False
    assert insert.insert_text("   \n ") is False


def test_clipboard_roundtrip_restores_previous():
    original = insert.get_clipboard_text()
    try:
        assert insert.set_clipboard_text("проверка буфера")
        assert insert.get_clipboard_text() == "проверка буфера"
    finally:
        if original is not None:
            insert.set_clipboard_text(original)


def test_foreground_window_returns_pair():
    hwnd, title = insert.foreground_window()
    assert isinstance(hwnd, int)
    assert isinstance(title, str)


# --- определение приложения ----------------------------------------------

def test_style_for_terminal_and_editor():
    cfg = cfg_mod.load()
    app, style = daemon.style_for(cfg, "Windows Terminal — powershell")
    assert app == "terminal"
    assert "пунктуац" in style
    app, _ = daemon.style_for(cfg, "main.py - Visual Studio Code")
    assert app == "code"
    assert daemon.style_for(cfg, "Блокнот")[0] == ""
