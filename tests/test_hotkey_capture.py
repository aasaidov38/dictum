"""Назначение горячей клавиши: правый Alt приходит как AltGr (Ctrl+Alt).

Windows на многих раскладках шлёт при нажатии правого Alt сначала левую Ctrl,
а через миллисекунды Alt_R. Поле горячей клавиши показывало «Левый Ctrl +
Правый Alt», и сохранить правый Alt было нельзя.
"""
from __future__ import annotations

from dictum.ui.keys import is_altgr_pair
from dictum.ui.settings import Settings


class Event:
    def __init__(self, keysym, keycode=0, state=0):
        self.keysym = keysym
        self.keycode = keycode
        self.state = state


def dialog():
    d = Settings.__new__(Settings)
    d.held = []
    d.pending = None
    d._last_press = 0.0
    return d


def test_altgr_pair_detected():
    assert is_altgr_pair(["ctrl_l"], "alt_r", 15)
    assert not is_altgr_pair(["ctrl_l"], "alt_r", 500)
    assert not is_altgr_pair(["ctrl_l", "shift_l"], "alt_r", 5)
    assert not is_altgr_pair(["shift_l"], "alt_r", 5)
    assert not is_altgr_pair(["ctrl_l"], "alt_l", 5)


def test_right_alt_with_altgr_shadow_is_one_key():
    d = dialog()
    d._press(Event("Control_L", 0x11))
    d._press(Event("Alt_R", 0xA5))
    assert d.held == ["alt_r"]
    assert d.pending == "alt_r"


def test_real_ctrl_alt_combo_is_kept():
    d = dialog()
    d._press(Event("Control_L", 0x11))
    d._last_press -= 1.0
    d._press(Event("Alt_L", 0xA4))
    assert d.pending == "ctrl_l+alt_l"
    assert d.held == ["ctrl_l", "alt_l"]


def test_modifier_plus_letter_still_works():
    d = dialog()
    d._press(Event("Control_L", 0x11))
    d._press(Event("f", 0x46))
    assert d.pending == "ctrl_l+f"

