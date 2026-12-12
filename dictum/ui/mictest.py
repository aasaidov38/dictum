"""Окно проверки микрофона: уровень в реальном времени и пробное распознавание.

Кнопка в настройках раньше только писала строку в журнал, поэтому «ничего не
происходило». Здесь виден весь путь: уровень, вердикт и что именно услышал
распознаватель — по этому понятно, дело в микрофоне, в громкости или в модели.
"""
from __future__ import annotations

import queue
import threading
import tkinter as tk

from ..mictest import MIC_TEST_SECONDS
from . import theme as T

PHASE_LISTEN = "Слушаю… говорите"
PHASE_RECOGNIZE = "Распознаю…"

VERDICT_COLORS = {
    "ok": "#2F8F5B",
    "quiet": "#B8791B",
    "silent": "#C0392B",
    "loud": "#B8791B",
    "error": "#C0392B",
}


class MicTestDialog:
    """Модальное окно проверки. Один экземпляр на окно настроек."""

    def __init__(self, parent, theme, runner, device_name: str, seconds: float = MIC_TEST_SECONDS,
                 on_close=None, device=None) -> None:
        self.theme, self.runner, self.seconds = theme, runner, float(seconds)
        self.on_close = on_close
        self.device = device          # что выбрано в списке; None — системный по умолчанию
        self._parent = parent
        self._size: tuple[int, int] | None = None
        # Закрытие окна не убивает рабочий поток, а просит его остановиться:
        # runner проверяет событие между шагами и отпускает микрофон.
        self._cancel = threading.Event()
        self._queue: queue.Queue = queue.Queue()
        self._level = 0.0
        self._target = 0.0
        self._after = None
        self._alive = True
        self._busy = False
        p = theme.p

        self.window = window = tk.Toplevel(parent)
        window.withdraw()
        window.title("Проверка микрофона")
        window.configure(bg=T.PAGE)
        window.resizable(False, False)
        window.protocol("WM_DELETE_WINDOW", self.close)
        width = p(420)
        self.width = width
        pad = p(T.PAGE_PAD)

        theme.label(window, "Проверка микрофона", font=theme.title, bg=T.PAGE).pack(
            anchor="w", padx=pad, pady=(p(14), 0))
        theme.label(window, f"Микрофон: {device_name}", muted=True, bg=T.PAGE, wraplength=width - 2 * pad).pack(
            anchor="w", padx=pad)
        self.hint = theme.label(
            window, f"Скажите любую фразу — запишу {self.seconds:.0f} секунды, покажу уровень "
                    "и что услышал распознаватель.", muted=True, bg=T.PAGE, wraplength=width - 2 * pad)
        self.hint.pack(anchor="w", padx=pad, pady=(p(6), p(10)))

        self.meter = tk.Canvas(window, width=width - 2 * pad, height=p(10), bg=T.PAGE,
                               bd=0, highlightthickness=0)
        self.meter.pack(anchor="w", padx=pad)

        self.phase = theme.label(window, "", muted=True, bg=T.PAGE)
        self.phase.pack(anchor="w", padx=pad, pady=(p(6), 0))

        self.headline = theme.label(window, "", font=theme.section, bg=T.PAGE,
                                    wraplength=width - 2 * pad)
        self.headline.pack(anchor="w", padx=pad, pady=(p(8), 0))
        self.details = theme.label(window, "", muted=True, bg=T.PAGE,
                                   wraplength=width - 2 * pad)
        self.details.pack(anchor="w", padx=pad, pady=(p(4), 0))

        buttons = tk.Frame(window, bg=T.PAGE)
        buttons.pack(fill="x", padx=pad, pady=(p(14), p(12)))
        self.retry = T.Button(buttons, theme, "Ещё раз", self.start, outline=True)
        self.retry.pack(side="left")
        T.Button(buttons, theme, "Закрыть", self.close, primary=True).pack(side="right")

        self._draw_meter(0.0)
        T.round_window_corners(window)
        self._centre(parent)
        window.deiconify()
        self.start()

    # --- геометрия --------------------------------------------------------

    def _centre(self, parent) -> None:
        self.window.update_idletasks()
        w, h = self.window.winfo_reqwidth(), self.window.winfo_reqheight()
        self._size = (w, h)
        try:
            x = parent.winfo_rootx() + max(0, (parent.winfo_width() - w) // 2)
            y = parent.winfo_rooty() + max(0, (parent.winfo_height() - h) // 2)
        except tk.TclError:
            x = y = 100
        # Окно поверх настроек: под панель задач ему тоже заезжать нельзя.
        frame_w, frame_h = T.frame_extents(self.window)
        area = T.work_area()
        if area:
            x = max(area[0], min(x, area[2] - w - frame_w))
            y = max(area[1], min(y, area[3] - h - frame_h))
        self.window.geometry(f"{w}x{h}+{x}+{y}")

    # --- запуск -----------------------------------------------------------

    def start(self) -> None:
        """Одна проверка: запись -> уровень -> распознавание."""
        if self._busy or not self._alive:
            return
        self._busy = True
        self._target = 0.0
        self.retry.set_enabled(False)
        self.headline.configure(text="", fg=T.TEXT)
        self.details.configure(text="")
        self.phase.configure(text=PHASE_LISTEN)
        self._draw_meter(0.0)
        threading.Thread(target=self._work, name="dictum-mic-test", daemon=True).start()
        self._poll()

    def _work(self) -> None:
        try:
            report = self.runner(self._on_level, self._on_phase,
                                 device=self.device, cancel=self._cancel)
        except Exception as e:  # noqa: BLE001 - показать причину важнее, чем тип
            from ..mictest import MicReport

            report = MicReport(seconds=0.0, sample_rate=0, level_db=-120.0, peak_db=-120.0,
                               error=f"{type(e).__name__}: {e}")
        self._queue.put(report)

    def _on_level(self, value: float) -> None:
        self._target = max(0.0, min(1.0, float(value)))

    def _on_phase(self, text: str) -> None:
        self._queue.put(("phase", text))

    # --- отрисовка --------------------------------------------------------

    def _poll(self) -> None:
        if not self._alive:
            return
        # Уровень догоняет цель плавно: стрелка не дёргается от каждого блока.
        self._level += (self._target - self._level) * (0.5 if self._target > self._level else 0.12)
        self._draw_meter(self._level)
        try:
            while True:
                item = self._queue.get_nowait()
                if isinstance(item, tuple) and item and item[0] == "phase":
                    self.phase.configure(text=str(item[1]))
                else:
                    self._finish(item)
                    return
        except queue.Empty:
            pass
        if self._alive:
            self._after = self.window.after(50, self._poll)

    def _finish(self, report) -> None:
        self._busy = False
        self._level = self._target = 0.0
        self._draw_meter(0.0)
        self.phase.configure(text=f"Готово: {report.seconds:.1f} с записи")
        self.headline.configure(text=report.headline(),
                                fg=VERDICT_COLORS.get(report.verdict, T.TEXT))
        self.details.configure(text="\n".join(report.details()))
        self.retry.set_enabled(True)
        self.window.update_idletasks()
        self._fit()

    def _fit(self) -> None:
        """Окно подстраивается под длину подсказки и распознанный текст.

        Центрируем только когда размер действительно изменился: иначе окно,
        которое пользователь сдвинул, прыгало бы на место после каждой проверки.
        """
        try:
            self.window.update_idletasks()
            size = (self.window.winfo_reqwidth(), self.window.winfo_reqheight())
            if size != self._size:
                self._centre(self._parent)
        except tk.TclError:
            pass

    def _draw_meter(self, value: float) -> None:
        try:
            self.meter.delete("all")
        except tk.TclError:
            return
        p = self.theme.p
        w, h = int(self.meter.winfo_reqwidth()), int(self.meter.winfo_reqheight())
        T.rounded_rect(self.meter, 0, 0, w, h, h / 2, fill=T.SEGMENT_BG)
        fill = max(0, min(w, int(w * value)))
        if fill >= h:
            T.rounded_rect(self.meter, 0, 0, fill, h, h / 2, fill=T.ACCENT)
        elif fill > 0:
            self.meter.create_rectangle(0, 0, fill, h, fill=T.ACCENT, outline="")

    # --- закрытие ---------------------------------------------------------

    def close(self) -> None:
        self._alive = False
        self._cancel.set()
        if self._after is not None:
            try:
                self.window.after_cancel(self._after)
            except tk.TclError:
                pass
            self._after = None
        try:
            self.window.destroy()
        except tk.TclError:
            pass
        if self.on_close is not None:
            self.on_close()
