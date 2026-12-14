"""Окно загрузки весов: один раз скачать 1,7 ГБ вместо установщика на два.

Показывает прогресс, позволяет поставить паузу (просто закрыть — докачка
продолжится с места) и принять архив из файла для машины без интернета.
"""
from __future__ import annotations

import logging
import threading
import tkinter as tk
from tkinter import filedialog, ttk

from .. import models, update
from . import theme as T

LOG = logging.getLogger("dictum.ui.models")


class ModelsDialog:
    def __init__(self, parent, theme: T.Theme, cfg: dict | None = None,
                 on_close=None, on_ready=None) -> None:
        self.theme = theme
        self.cfg = cfg or {}
        self.on_close = on_close
        self.on_ready = on_ready
        self._cancel = threading.Event()
        self._busy = False
        p = theme.p

        self.window = window = tk.Toplevel(parent)
        window.withdraw()
        window.title("Модели распознавания")
        window.configure(bg=T.PAGE)
        window.resizable(False, False)
        window.transient(parent)
        window.protocol("WM_DELETE_WINDOW", self.close)
        self._icon = T.app_icon()
        if self._icon is not None:
            try:
                window.iconphoto(False, self._icon)
            except tk.TclError:
                pass

        pad = p(18)
        tk.Label(window, text="Нужны модели распознавания", bg=T.PAGE, fg=T.TEXT,
                 font=("Golos Text", -18, "bold")).pack(anchor="w", padx=pad, pady=(pad, p(6)))
        tk.Label(
            window,
            text="Для диктовки нужны веса GigaAM, whisper и пунктуации — около 1,7 ГБ.\n"
                 "Скачиваются один раз и остаются на диске: при обновлении приложения\n"
                 "их не придётся качать заново.",
            bg=T.PAGE, fg=T.MUTED, justify="left",
            font=("Golos Text", -13), wraplength=p(520),
        ).pack(anchor="w", padx=pad)

        bar = tk.Frame(window, bg=T.PAGE)
        bar.pack(fill="x", padx=pad, pady=(p(14), 0))
        self.progress = ttk.Progressbar(bar, orient="horizontal", length=p(520),
                                        mode="determinate", maximum=100)
        self.progress.pack(fill="x")
        self.status = tk.Label(window, text="Модели не найдены.", bg=T.PAGE, fg=T.MUTED,
                               font=("Golos Text", -12), anchor="w")
        self.status.pack(fill="x", padx=pad, pady=(p(6), 0))

        row = tk.Frame(window, bg=T.PAGE)
        row.pack(fill="x", padx=pad, pady=(p(12), pad))
        self.download_btn = T.Button(row, theme, "Скачать 1,7 ГБ", self.start_download,
                                     primary=True)
        self.download_btn.pack(side="left")
        self.archive_btn = T.Button(row, theme, "У меня есть архив…", self.pick_archive,
                                    outline=True)
        self.archive_btn.pack(side="left", padx=(p(6), 0))
        self.later_btn = T.Button(row, theme, "Позже", self.close)
        self.later_btn.pack(side="right")

        self._refresh()
        window.update_idletasks()
        width, height = p(600), window.winfo_reqheight()
        area = T.work_area()
        if area:
            width = min(width, area[2] - area[0] - 40)
            height = min(height, area[3] - area[1] - 40)
        parent_x = parent.winfo_rootx() if parent is not None else 0
        parent_y = parent.winfo_rooty() if parent is not None else 0
        parent_w = parent.winfo_width() if parent is not None else 0
        parent_h = parent.winfo_height() if parent is not None else 0
        window.geometry(
            f"{width}x{height}+{max(0, parent_x + (parent_w - width) // 2)}"
            f"+{max(0, parent_y + (parent_h - height) // 2)}"
        )
        window.deiconify()

    def _refresh(self):
        if models.has_models():
            version = models.installed_version() or "на диске"
            self.status.configure(text=f"Модели уже на месте ({version}).")
            self.download_btn.set_enabled(False)

    def _set_busy(self, busy: bool):
        self._busy = busy
        self.download_btn.set_enabled(not busy)
        self.archive_btn.set_enabled(not busy)
        self.later_btn.set_enabled(not busy)

    def start_download(self):
        if self._busy:
            return
        if models.has_models():
            self.close()
            return
        self._cancel.clear()
        self._set_busy(True)
        self.status.configure(text="Получаю манифест…")
        self.progress.configure(value=0)

        def work():
            try:
                manifest = models.fetch_manifest(models.manifest_url(self.cfg))
                self._post(lambda: self.status.configure(
                    text=f"Качаю модели {manifest.version}: {update.human_bytes(manifest.bytes)}"))
                models.download_and_install(
                    manifest,
                    on_progress=lambda done, total: self._post(
                        lambda: self._progress(done, total)),
                    cancel=self._cancel,
                )
                self._post(self._done)
            except models.ModelsError as err:
                self._failed_later(str(err))
            except Exception as err:  # noqa: BLE001 - окно не должно падать
                self._failed_later(f"{type(err).__name__}: {err}")

        threading.Thread(target=work, daemon=True).start()

    def pick_archive(self):
        path = filedialog.askopenfilename(
            parent=self.window, title="Архив весов Dictum",
            filetypes=[("Архив", "*.zip"), ("Все файлы", "*.*")],
        )
        if not path:
            return
        self._set_busy(True)
        self.status.configure(text="Распаковываю архив…")

        def work():
            try:
                version = models.install_from_archive(path)
                self._post(lambda: self._done(version))
            except Exception as err:  # noqa: BLE001
                self._failed_later(f"{type(err).__name__}: {err}")

        threading.Thread(target=work, daemon=True).start()

    def _failed_later(self, reason: str) -> None:
        """Показать причину отказа, не замыкаясь на переменную из except.

        Переменная из `except ... as err` удаляется сразу после блока, поэтому
        `lambda: self._failed(str(err))` падала с NameError уже в главном
        потоке: окно оставалось на «Получаю манифест…» с мёртвыми кнопками.
        """
        LOG.warning("веса не установлены: %s", reason)
        self._post(lambda: self._failed(reason))

    def _post(self, fn):
        try:
            self.window.after(0, fn)
        except tk.TclError:
            pass

    def _progress(self, done: int, total: int):
        if total:
            self.progress.configure(value=min(100, done * 100 / total))
            self.status.configure(
                text=f"Скачано {update.human_bytes(done)} из {update.human_bytes(total)}"
            )
        else:
            self.status.configure(text=f"Скачано {update.human_bytes(done)}")

    def _done(self, version: str | None = None):
        self._set_busy(False)
        self.progress.configure(value=100)
        self.status.configure(text=f"Модели установлены ({version or models.installed_version()}).")
        if self.on_ready is not None:
            try:
                self.on_ready()
            except Exception:  # noqa: BLE001 - прогрев не должен ломать окно
                pass
        self.download_btn.set_enabled(False)

    def _failed(self, reason: str):
        self._set_busy(False)
        self.progress.configure(value=0)
        self.status.configure(text=f"Не удалось: {reason}")

    def close(self):
        self._cancel.set()
        try:
            self.window.grab_release()
        except tk.TclError:
            pass
        self.window.destroy()
        if self.on_close is not None:
            self.on_close()
