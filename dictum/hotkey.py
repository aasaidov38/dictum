"""Горячая клавиша диктовки: зажал — говорю, отпустил — вставилось.

Режимы (см. Trigger):
  hold   — держать клавишу (как рация);
  auto   — держать ИЛИ быстро нажать дважды (запись «защёлкивается»);
  toggle — нажал-отпустил раз, потом ещё раз, чтобы закончить.

На Windows состояние клавиш можно опрашивать через user32 или получать
события через глобальный хук pynput.
"""
from __future__ import annotations

import ctypes
import threading
import time
from dataclasses import dataclass
from typing import Callable

user32 = ctypes.WinDLL("user32")
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short

KEY_ALIASES = {
    "ctrl_l": "ctrl_l",
    "ctrl_r": "ctrl_r",
    "shift_l": "shift_l",
    "shift_r": "shift_r",
    "alt_l": "alt_l",
    "alt_r": "alt_r",
    "win_l": "cmd",
    "win_r": "cmd_r",
    "cmd": "cmd",
    "cmd_r": "cmd_r",
    "esc": "esc",
    "space": "space",
    "caps_lock": "caps_lock",
    "scroll_lock": "scroll_lock",
    "tab": "tab",
    "pause": "pause",
    "insert": "insert",
} | {f"f{i}": f"f{i}" for i in range(1, 25)}

# Виртуальные коды Windows для опроса состояния клавиш.
VK_CODES = {
    "ctrl_l": 0xA2,
    "ctrl_r": 0xA3,
    "shift_l": 0xA0,
    "shift_r": 0xA1,
    "alt_l": 0xA4,
    "alt_r": 0xA5,
    "cmd": 0x5B,
    "cmd_r": 0x5C,
    "esc": 0x1B,
    "space": 0x20,
    "caps_lock": 0x14,
    "scroll_lock": 0x91,
    "tab": 0x09,
    "pause": 0x13,
    "insert": 0x2D,
} | {f"f{i}": 0x6F + i for i in range(1, 25)}


def vk_of(name: str) -> int:
    if name in VK_CODES:
        return VK_CODES[name]
    if len(name) == 1 and name.isalnum():
        return ord(name.upper())
    raise ValueError(f"нет виртуального кода для клавиши {name}")


@dataclass
class HotkeySpec:
    keys: tuple[str, ...]
    mode: str = "hold"
    max_hold_s: float = 120.0
    tap_ms: int = 350
    double_tap_ms: int = 450

    @classmethod
    def parse(
        cls,
        spec: str,
        mode: str = "hold",
        max_hold_s: float = 120.0,
        tap_ms: int = 350,
        double_tap_ms: int = 450,
    ) -> "HotkeySpec":
        parts = [p.strip().lower().replace(" ", "") for p in (spec or "").split("+")]
        parts = [p for p in parts if p]
        # «ctrl» без стороны — берём левую, как это делает Windows по умолчанию
        fixed = []
        for p in parts:
            if p == "ctrl":
                p = "ctrl_l"
            elif p == "shift":
                p = "shift_l"
            elif p == "alt":
                p = "alt_l"
            if p not in KEY_ALIASES and not (len(p) == 1 and p.isalnum()):
                raise ValueError(f"неизвестная клавиша в горячей комбинации: {p}")
            fixed.append(p)
        if not fixed:
            raise ValueError("пустая горячая комбинация")
        return cls(
            keys=tuple(fixed), mode=mode, max_hold_s=max_hold_s,
            tap_ms=int(tap_ms), double_tap_ms=int(double_tap_ms),
        )


class Trigger:
    """Автомат нажатия: из «клавиша вниз/вверх» делает start / latch / stop / cancel.

    Время передаётся аргументом `now` (по умолчанию time.monotonic) — так автомат
    проверяется тестами без пауз. Колбэки зовутся под внутренней блокировкой
    (RLock), поэтому могут безопасно вызывать методы самого автомата.
    """

    def __init__(
        self,
        mode: str = "auto",
        tap_ms: int = 350,
        double_tap_ms: int = 450,
        max_hold_s: float = 120.0,
        on_start: Callable[[], None] | None = None,
        on_latch: Callable[[], None] | None = None,
        on_stop: Callable[[], None] | None = None,
        on_cancel: Callable[[], None] | None = None,
    ) -> None:
        self.mode = mode if mode in ("hold", "auto", "toggle") else "auto"
        self.tap_s = tap_ms / 1000.0
        self.double_tap_s = double_tap_ms / 1000.0
        self.max_hold_s = float(max_hold_s)
        self._on_start = on_start
        self._on_latch = on_latch
        self._on_stop = on_stop
        self._on_cancel = on_cancel
        self._state = "idle"
        self._down = False  # клавиша сейчас физически нажата (гасит автоповтор)
        self._started_at = 0.0
        self._deadline = 0.0
        self._lock = threading.RLock()

    @property
    def state(self) -> str:
        return self._state

    @property
    def latched(self) -> bool:
        return self._state == "latched"

    @staticmethod
    def _call(fn: Callable[[], None] | None) -> None:
        if fn is not None:
            fn()

    def _begin(self, now: float) -> None:
        self._started_at = now
        self._state = "held"
        self._call(self._on_start)

    def _finish(self, callback: Callable[[], None] | None) -> None:
        self._state = "idle"
        self._call(callback)

    def press(self, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        with self._lock:
            if self._down:
                return  # автоповтор клавиши или повторный опрос
            self._down = True
            state = self._state
            if state == "idle":
                if self.mode == "toggle":
                    self._started_at = now
                    self._state = "latched"
                    self._call(self._on_start)
                    self._call(self._on_latch)
                else:
                    self._begin(now)
            elif self.mode == "auto" and state == "wait_tap":
                self._state = "latched"
                self._call(self._on_latch)
            elif state == "latched":
                self._finish(self._on_stop)

    def release(self, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        with self._lock:
            if not self._down:
                return
            self._down = False
            if self._state != "held":
                return
            if self.mode == "hold" or now - self._started_at >= self.tap_s:
                self._finish(self._on_stop)
            else:  # короткий тап: запись не трогаем, ждём второе нажатие
                self._state = "wait_tap"
                self._deadline = now + self.double_tap_s

    def cancel(self) -> None:
        with self._lock:
            if self._state == "idle":
                return
            self._finish(self._on_cancel)

    def tick(self, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        with self._lock:
            if self._state == "idle":
                return
            if self._state == "wait_tap" and now >= self._deadline:
                self._finish(self._on_stop)
            elif now - self._started_at >= self.max_hold_s:
                self._finish(self._on_stop)


def _trigger_for(spec: HotkeySpec, on_start, on_stop, on_cancel, on_latch) -> Trigger:  # noqa: ANN001
    return Trigger(
        mode=spec.mode,
        tap_ms=spec.tap_ms,
        double_tap_ms=spec.double_tap_ms,
        max_hold_s=spec.max_hold_s,
        on_start=on_start,
        on_latch=on_latch,
        on_stop=on_stop,
        on_cancel=on_cancel,
    )


class HotkeyListener:
    """Слушает клавиатуру (хук pynput) и гонит нажатия через Trigger."""

    def __init__(
        self,
        spec: HotkeySpec,
        on_start: Callable[[], None],
        on_stop: Callable[[], None],
        on_cancel: Callable[[], None] | None = None,
        on_tick: Callable[[], None] | None = None,
        on_latch: Callable[[], None] | None = None,
    ) -> None:
        self.spec = spec
        self.on_start = on_start
        self.on_stop = on_stop
        self.on_cancel = on_cancel
        self.on_tick = on_tick
        self.trigger = _trigger_for(spec, on_start, on_stop, on_cancel, on_latch)
        self._pressed: set[str] = set()
        self._combo_down = False
        self._lock = threading.Lock()
        self._listener = None

    # --- разбор клавиш ----------------------------------------------------

    @staticmethod
    def _name(key) -> str:  # noqa: ANN001
        from pynput import keyboard

        if isinstance(key, keyboard.Key):
            raw = key.name
            if raw.startswith("ctrl"):
                return "ctrl_l" if raw == "ctrl" else raw
            if raw.startswith("alt") or raw.startswith("shift"):
                return raw
            return {"cmd_l": "cmd"}.get(raw, raw)
        char = getattr(key, "char", None)
        if char:
            low = char.lower()
            if low in ("\x03",):
                return "ctrl_c"
            return low
        return str(key)

    def _matches(self, held: set[str]) -> bool:
        return all(k in held for k in self.spec.keys)

    # --- события ----------------------------------------------------------

    def _press(self, key) -> None:  # noqa: ANN001
        name = self._name(key)
        if name == "esc" and self.trigger.state != "idle":
            self.trigger.cancel()  # после отмены ждём отпускания комбинации
            return
        with self._lock:
            self._pressed.add(name)
            edge = not self._combo_down and self._matches(self._pressed)
            if edge:
                self._combo_down = True
        if edge:
            self.trigger.press()

    def _release(self, key) -> None:  # noqa: ANN001
        name = self._name(key)
        with self._lock:
            self._pressed.discard(name)
            if name in ("ctrl_l", "ctrl_r"):
                self._pressed.discard("ctrl")
            edge = self._combo_down and not self._matches(self._pressed)
            if edge:
                self._combo_down = False
        if edge:
            self.trigger.release()

    def poll(self) -> None:
        """Сторож: окно второго тапа и таймаут зависшей записи."""
        self.trigger.tick()
        if self.on_tick:
            self.on_tick()

    def start(self) -> None:
        from pynput import keyboard

        self._listener = keyboard.Listener(on_press=self._press, on_release=self._release)
        self._listener.start()

    def stop(self) -> None:
        if self._listener is not None:
            self._listener.stop()
            self._listener = None


class HotkeyPoller:
    """Отслеживает горячую клавишу опросом состояния клавиатуры Windows."""

    def __init__(
        self,
        spec: HotkeySpec,
        on_start: Callable[[], None],
        on_stop: Callable[[], None],
        on_cancel: Callable[[], None] | None = None,
        interval: float = 0.012,
        ignore: Callable[[], bool] | None = None,
        on_latch: Callable[[], None] | None = None,
    ) -> None:
        self.spec = spec
        self.on_start = on_start
        self.on_stop = on_stop
        self.on_cancel = on_cancel
        self.trigger = _trigger_for(spec, on_start, on_stop, on_cancel, on_latch)
        # Пока идёт вставка, демон сам шлёт Ctrl и Shift — их нельзя принимать
        # за нажатие горячей клавиши, иначе диктовка запускается сама собой.
        self._ignore = ignore
        self._interval = interval
        self._keys = tuple(vk_of(KEY_ALIASES.get(key, key)) for key in spec.keys)
        self._stopped = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stopped.clear()
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()

    def stop(self) -> None:
        with self._lock:
            self._stopped.set()
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            # Колбэк может задержаться, поэтому ожидание ограничено.
            thread.join(timeout=1.0)

    @staticmethod
    def _is_down(vk: int) -> bool:
        return bool(user32.GetAsyncKeyState(vk) & 0x8000)

    def _run(self) -> None:
        was_down = esc_was_down = False
        trigger = self.trigger
        while not self._stopped.is_set():
            down = all(self._is_down(vk) for vk in self._keys)
            esc_down = self._is_down(VK_CODES["esc"])
            pressed = down and not was_down
            released = was_down and not down
            cancelled = esc_down and not esc_was_down
            was_down, esc_was_down = down, esc_down
            now = time.monotonic()

            if self._ignore is not None and self._ignore():
                # Свои же нажатия (Ctrl+V, прогрев Shift) не должны ничего зажигать.
                self._stopped.wait(self._interval)
                continue

            # После отмены ждём отпускания: Trigger гасит press, пока не было release.
            if cancelled:
                trigger.cancel()
            elif pressed:
                trigger.press(now)
            elif released:
                trigger.release(now)
            trigger.tick(now)

            self._stopped.wait(self._interval)
