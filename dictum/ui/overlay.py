"""Пассивный индикатор диктовки."""

import ctypes
import math
import time
import tkinter as tk
from collections import deque
from ctypes import wintypes

from .dpi import scale_factor

# Логические пиксели (100 %); реальный размер = логический × системный масштаб.
TRANSPARENT = "#ff00ff"
BACKGROUND, TEXT = "#101114", "#f2f3f5"
ACCENTS = {
    "listening": "#ff4d4f",
    "processing": "#4dabf7",
    "done": "#51cf66",
    "error": "#ff6b6b",
    "message": "#4dabf7",
}
BADGE_BG, BADGE_FG = "#3a2228", "#ff9495"

# Два размера. compact ровно вдвое меньше по площади (360×46 против 520×64),
# normal оставлен для больших экранов и выбирается в настройках.
SIZES = {
    "compact": {
        "width": 360, "height": 46, "radius": 13, "margin": 64,
        "dot": 18, "pulse": 4.2, "pulse_amp": 1.0,
        "bars": 20, "bar_from": 32, "bar_step": 4.6, "bar_width": 2.4,
        "bar_height": 22, "bar_min": 3,
        "timer_x": 128, "timer_font": 13,
        "label_x": 176, "label_font": 11,
        "badge_font": 9, "badge_width": 72, "badge_height": 20,
    },
    "normal": {
        "width": 520, "height": 64, "radius": 18, "margin": 72,
        "dot": 24, "pulse": 5, "pulse_amp": 1.3,
        "bars": 28, "bar_from": 42, "bar_step": 6, "bar_width": 3,
        "bar_height": 32, "bar_min": 4,
        "timer_x": 218, "timer_font": 17,
        "label_x": 294, "label_font": 15,
        "badge_font": 12, "badge_width": 97, "badge_height": 26,
    },
}
DEFAULT_SIZE = "compact"
BADGE_MARGIN = 15  # отступ плашки от правого края

# Полоски показывают историю уровня: 20 полосок по 30 мс — примерно полсекунды.
# Раньше высота каждой полоски считалась от синусоиды и не зависела от сигнала:
# при тишине полоски «дышали» сами по себе, а при речи не попадали в голос.
TRACE_DECAY = 0.999    # затухание плавающего пика за кадр (~20 с до половины)
TRACE_GAMMA = 0.85    # нижние уровни выше: тихая речь тоже видна
TRACE_FLOOR = 0.02     # ниже этого — сигнала нет, полоски стоят минимальными


def _work_area():
    rect = wintypes.RECT()
    spi = ctypes.windll.user32.SystemParametersInfoW
    spi.argtypes = (wintypes.UINT, wintypes.UINT, wintypes.LPVOID, wintypes.UINT)
    if not spi(0x0030, 0, ctypes.byref(rect), 0):  # SPI_GETWORKAREA
        raise ctypes.WinError()
    return rect


def _make_passive(window):
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    # winfo_id — дочернее окно Tk. Стили нужны внешней оболочке Toplevel.
    get_parent = user32.GetParent
    get_parent.argtypes = (wintypes.HWND,)
    get_parent.restype = wintypes.HWND
    hwnd = get_parent(window.winfo_id())
    if not hwnd:
        raise ctypes.WinError()
    get_style = user32.GetWindowLongW
    get_style.argtypes = (wintypes.HWND, ctypes.c_int)
    get_style.restype = wintypes.LONG
    set_style = user32.SetWindowLongW
    set_style.argtypes = (*get_style.argtypes, wintypes.LONG)
    set_style.restype = wintypes.LONG
    index = -20  # GWL_EXSTYLE
    no_activate, transparent, tool_window, layered = 0x08000000, 0x20, 0x80, 0x80000
    ctypes.set_last_error(0)
    previous = set_style(hwnd, index, get_style(hwnd, index)
                         | no_activate | transparent | tool_window | layered)
    if not previous and ctypes.get_last_error():
        raise ctypes.WinError(ctypes.get_last_error())


class LevelTrace:
    """История уровня микрофона для полосок виджета.

    Значения приходят уже нормированными в 0..1 (это делает Recorder по
    реальному RMS). Здесь — только лента: новые справа, старые уезжают влево,
    а общая высота считается от плавающего пика, иначе тихая гарнитура
    рисует полоски в четверть высоты и кажется, что микрофон молчит.
    """

    def __init__(self, length: int) -> None:
        self.length = max(1, int(length))
        self.values: deque[float] = deque([0.0] * self.length, maxlen=self.length)
        self.peak = 0.0

    def push(self, value: float) -> None:
        v = 0.0 if value is None else float(value)
        v = min(1.0, max(0.0, v))
        self.values.append(v)
        self.peak = max(v, self.peak * TRACE_DECAY)

    def clear(self) -> None:
        self.values = deque([0.0] * self.length, maxlen=self.length)
        self.peak = 0.0

    def heights(self, full: float, minimum: float) -> list[float]:
        """Высоты полосок: минимум в тишине, полная высота на пике речи."""
        cap = max(self.peak, TRACE_FLOOR)
        out: list[float] = []
        for value in self.values:
            share = min(1.0, value / cap)
            grown = minimum + (full - minimum) * (share ** TRACE_GAMMA)
            out.append(grown)
        return out


class Overlay:
    def __init__(self, root, scale=None, size=DEFAULT_SIZE):
        self.scale = scale if scale else scale_factor()
        self.size = size if size in SIZES else DEFAULT_SIZE
        spec = SIZES[self.size]
        px = self._px
        self.width, self.height = px(spec["width"]), px(spec["height"])
        self.mid = self.height // 2
        self.radius, self.margin = px(spec["radius"]), px(spec["margin"])
        self.dot_x, self.pulse = px(spec["dot"]), max(1, px(spec["pulse"]))
        self.pulse_amp = max(1, px(spec["pulse_amp"]))
        self.bar_from, self.bar_step = px(spec["bar_from"]), px(spec["bar_step"])
        self.bar_width = max(1, px(spec["bar_width"]))
        self.bar_height, self.bar_min = px(spec["bar_height"]), max(1, px(spec["bar_min"]))
        self.badge_right = self.width - px(BADGE_MARGIN)
        self.badge_left = self.badge_right - px(spec["badge_width"])
        self.label_x = px(spec["label_x"])
        # Текст не залезает на плашку: перенос считаем по свободной ширине.
        self.label_width = max(px(24), self.badge_left - self.label_x - px(6))
        timer_font = max(6, px(spec["timer_font"]))
        label_font = max(6, px(spec["label_font"]))
        badge_font = max(6, px(spec["badge_font"]))

        self.window = window = tk.Toplevel(root, takefocus=False)
        window.withdraw()
        window.overrideredirect(True)
        window.attributes("-topmost", True, "-alpha", 0.94, "-transparentcolor", TRANSPARENT)
        self.canvas = tk.Canvas(window, width=self.width, height=self.height, bg=TRANSPARENT,
                                highlightthickness=0, borderwidth=0, takefocus=False)
        self.canvas.pack(fill="both", expand=True)
        self._draw_background()
        self.dot = self.canvas.create_oval(0, 0, 0, 0, width=0)
        self.bars = [self.canvas.create_rectangle(0, 0, 0, 0, width=0)
                     for _ in range(spec["bars"])]
        self.trace = LevelTrace(spec["bars"])
        self.timer = self.canvas.create_text(self._px(spec["timer_x"]), self.mid, anchor="w",
                                             fill=TEXT, font=("Consolas", -timer_font))
        self.label = self.canvas.create_text(self.label_x, self.mid, anchor="w",
                                             fill=TEXT, width=self.label_width,
                                             font=("Segoe UI", -label_font))
        badge_h = px(spec["badge_height"])
        self.badge = self.canvas.create_rectangle(
            self.badge_left, self.mid - badge_h // 2, self.badge_right,
            self.mid + badge_h // 2, width=0, fill=BADGE_BG)
        self.badge_text = self.canvas.create_text(
            (self.badge_left + self.badge_right) // 2, self.mid, text="ФИКСАЦИЯ",
            fill=BADGE_FG, font=("Segoe UI", -badge_font, "bold"))
        self.state = "idle"
        self.latched = False
        self.detail = ""
        self.accent = ""
        self.started = self.changed = time.monotonic()
        self.elapsed = 0
        self.target = self.level = 0.0
        self.frame = self.expiry = None
        # Tk создаёт внешнюю оболочку при первом показе. До настройки
        # Win32-стилей окно полностью прозрачно и отключено.
        window.attributes("-alpha", 0.0, "-disabled", True)
        window.deiconify()
        window.update_idletasks()
        window.withdraw()
        window.attributes("-alpha", 0.94, "-disabled", False)
        _make_passive(window)

    def _px(self, value):
        return round(value * self.scale)

    def _draw_background(self):
        r, w, h = self.radius, self.width, self.height
        for x, y, start in ((0, 0, 90), (w-2*r, 0, 0), (0, h-2*r, 180), (w-2*r, h-2*r, 270)):
            self.canvas.create_arc(x, y, x+2*r, y+2*r, start=start, extent=90,
                                   fill=BACKGROUND, outline="")
        self.canvas.create_rectangle(r, 0, w-r, h, fill=BACKGROUND, width=0)
        self.canvas.create_rectangle(0, r, w, h-r, fill=BACKGROUND, width=0)

    def set_level(self, value):
        self.target = min(1.0, max(0.0, float(value)))

    def set_latch(self, value):
        self.latched = bool(value)

    def show(self, state, detail="", ttl=2.5, kind="info"):
        if state != "idle" and state not in ACCENTS:
            return
        self._cancel_timers()
        now = time.monotonic()
        if self.state == "listening":
            self.elapsed = int(now - self.started)
        if state == "listening" and self.state != "listening":
            self.started = now
            self.elapsed = 0
            self.level = self.target = 0.0
            self.trace.clear()
        self.state, self.detail, self.changed = state, detail or "", now
        if state == "idle":
            self.latched = False
            self.elapsed = 0
            self.window.withdraw()
            return
        self.accent = ACCENTS["error" if kind == "error" else state]
        area = _work_area()
        x = (area.left + area.right - self.width) // 2
        y = area.bottom - self.height - self.margin
        self.window.geometry(f"{self.width}x{self.height}+{x}+{y}")
        self._animate()
        if self.window.state() == "withdrawn":
            self.window.deiconify()
        if state in ("done", "error", "message"):
            delay = 900 if state == "done" else max(0, int(float(ttl) * 1000))
            self.expiry = self.window.after(delay, self._expire)

    def _expire(self):
        self.expiry = None
        self.show("idle")

    def _animate(self):
        now = time.monotonic()
        phase = now - self.changed
        listening = self.state == "listening"
        elapsed = int(now - self.started) if listening else self.elapsed
        target = self.target if listening else 0.0
        self.level += (target - self.level) * (0.70 if target > self.level else 0.15)
        mid = self.mid
        pulse = self.pulse + self.pulse_amp * math.sin(phase * 7)
        self.canvas.coords(self.dot, self.dot_x - pulse, mid - pulse,
                           self.dot_x + pulse, mid + pulse)
        self.canvas.itemconfigure(self.dot, fill=self.accent)
        if listening:
            self.trace.push(self.level)
        heights = self.trace.heights(self.bar_height, self.bar_min)
        for i, bar in enumerate(self.bars):
            x = self.bar_from + i * self.bar_step
            height = heights[i] if i < len(heights) else self.bar_min
            self.canvas.coords(bar, x, mid - height / 2, x + self.bar_width, mid + height / 2)
            self.canvas.itemconfigure(bar, fill=self.accent if listening else "#35373f")
        self.canvas.itemconfigure(self.timer, text=f"{elapsed//60:02d}:{elapsed%60:02d}")
        label = {
            "listening": self.detail or "Esc — отмена",
            "processing": "Распознаю" + "." * (1 + int(phase * 4) % 3),
            "done": "✓ Готово",
            "error": self.detail or "Ошибка",
            "message": self.detail,
        }[self.state]
        if self.state == "done" and self.detail:
            label += "  " + self.detail
        self.canvas.itemconfigure(self.label, text=label)
        badge_state = "normal" if listening and self.latched else "hidden"
        for item in (self.badge, self.badge_text):
            self.canvas.itemconfigure(item, state=badge_state)
        self.frame = self.window.after(30, self._animate)

    def _cancel_timers(self):
        for job in (self.frame, self.expiry):
            if job is not None:
                self.window.after_cancel(job)
        self.frame = self.expiry = None

    def close(self):
        self._cancel_timers()
        self.window.destroy()
