"""Демонстрация виджета без микрофона и демона."""

import argparse
import math
import sys
import time
import tkinter as tk
from pathlib import Path

from .dpi import enable_dpi_awareness, scale_factor
from .overlay import Overlay


def main(argv=None):
    parser = argparse.ArgumentParser(description="Демонстрация виджета Dictum")
    parser.add_argument("--state", choices=("listening", "processing", "done", "error",
                                            "latched", "idle"), default="listening")
    parser.add_argument("--seconds", type=float, default=4.0, help="Длительность показа в секундах")
    parser.add_argument("--size", choices=("compact", "normal"), default="compact",
                        help="Размер виджета")
    parser.add_argument("--shot", type=Path, help="Путь для снимка PNG")
    parser.add_argument("--demo", action="store_true", help="Показать полный цикл диктовки")
    args = parser.parse_args(argv)
    if not math.isfinite(args.seconds) or args.seconds <= 0:
        parser.error("--seconds должен быть положительным конечным числом")

    enable_dpi_awareness()
    root = tk.Tk()
    root.withdraw()
    overlay = None
    jobs = []
    shot_failed = False
    try:
        overlay = Overlay(root, size=args.size)
        start = time.monotonic()

        def feed_level():
            if overlay.state == "listening":
                level = 0.60 + 0.25 * math.sin((time.monotonic() - start) * 9)
                overlay.set_level(level)
                level_job[0] = root.after(40, feed_level)

        def save_shot():
            nonlocal shot_failed
            from PIL import ImageGrab

            try:
                if not overlay.window.winfo_viewable():
                    raise RuntimeError("виджет скрыт")
                root.update()
                # Процесс DPI-aware: координаты Tk уже физические, масштаб не применяем.
                x, y = overlay.window.winfo_rootx(), overlay.window.winfo_rooty()
                shot = ImageGrab.grab(bbox=(x, y, x + overlay.width, y + overlay.height),
                                      include_layered_windows=True)
                shot.save(args.shot, format="PNG")
            except (OSError, RuntimeError) as error:
                shot_failed = True
                print(f"Не удалось сохранить снимок экрана: {error}", file=sys.stderr)

        state = "listening" if args.demo or args.state == "latched" else args.state
        overlay.set_latch(args.state == "latched" and not args.demo)
        overlay.show(state, {"error": "Окно сменилось", "done": "2,1 с"}.get(state))
        level_job = [None]
        feed_level()
        milliseconds = max(1, round(args.seconds * 1000))
        if args.demo:
            jobs.append(root.after(round(milliseconds * 0.37), overlay.show, "processing"))
            jobs.append(root.after(round(milliseconds * 0.60), overlay.show, "done"))
        if args.shot:
            jobs.append(root.after(min(400, milliseconds // 4), save_shot))
        jobs.append(root.after(milliseconds, root.quit))
        root.mainloop()
        if level_job[0] is not None:
            root.after_cancel(level_job[0])
    finally:
        for job in jobs:
            root.after_cancel(job)
        if overlay is not None:
            overlay.close()
        root.destroy()
    return int(shot_failed)


if __name__ == "__main__":
    raise SystemExit(main())
