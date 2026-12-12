"""Окно настроек целиком влезает в рабочую область экрана.

Проверяется настоящая геометрия: Tk задаёт клиентскую часть окна, а на экране
оно выше на заголовок и рамку. Без этой поправки низ с кнопками уезжал под
панель задач — на 1920×1200 при масштабе 125 % не хватало 40 пикселей.
"""
from __future__ import annotations

import copy
import sys

import pytest

from dictum import audio
from dictum import config as cfg_mod


def _tk_or_skip():  # noqa: ANN202
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("нет дисплея для Tk")
    root.withdraw()
    return root


def _outer_rect(window):  # noqa: ANN001, ANN202
    """Физические края окна на экране: (left, top, right, bottom)."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    hwnd = user32.GetParent(window.winfo_id()) or window.winfo_id()
    rect = wintypes.RECT()
    assert user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return rect.left, rect.top, rect.right, rect.bottom


def _settings(root):  # noqa: ANN001, ANN202
    from dictum.ui import UiActions
    from dictum.ui.settings import Settings

    audio_list = lambda: []  # noqa: E731
    audio.list_input_devices, saved = audio_list, audio.list_input_devices
    try:
        actions = UiActions(check_updates=lambda: None, install_update=lambda: None,
                            restart_for_update=lambda: None)
        return Settings(root, copy.deepcopy(cfg_mod.DEFAULT_CONFIG), actions, lambda: None)
    finally:
        audio.list_input_devices = saved


@pytest.mark.skipif(sys.platform != "win32", reason="рабочая область — только Windows")
def test_settings_window_fits_real_screen(monkeypatch):  # noqa: ANN001
    """На настоящем экране нижний край окна остаётся над панелью задач."""
    from dictum.ui import theme as T

    root = _tk_or_skip()
    win = _settings(root)
    try:
        root.update()
        win.window.update()
        area = T.work_area()
        assert area, "Windows не отдал рабочую область"
        left, top, right, bottom = _outer_rect(win.window)
        assert bottom <= area[3], f"низ окна {bottom} за рабочей областью {area[3]}"
        assert top >= area[1], f"верх окна {top} выше рабочей области {area[1]}"
        assert left >= area[0] and right <= area[2], f"окно шире рабочей области: {left}..{right}"
    finally:
        win.window.destroy()
        root.destroy()


@pytest.mark.skipif(sys.platform != "win32", reason="рабочая область — только Windows")
@pytest.mark.parametrize("height", [728, 1040])
def test_settings_window_shrinks_on_small_screen(monkeypatch, height):  # noqa: ANN001
    """На низком экране окно ужимается и оставляет прокрутку, а не вылезает."""
    from dictum.ui import theme as T

    area = (0, 0, 1366, height)
    monkeypatch.setattr(T, "work_area", lambda: area)
    root = _tk_or_skip()
    win = _settings(root)
    try:
        root.update()
        win.window.update()
        left, top, right, bottom = _outer_rect(win.window)
        assert bottom <= area[3], f"низ окна {bottom} за рабочей областью {area[3]}"
        assert top >= area[1]
        # Содержимое выше окна — значит список прокручивается, кнопки на месте.
        assert win.body.winfo_reqheight() > win._viewport
        assert win._bar_shown
    finally:
        win.window.destroy()
        root.destroy()
