"""Окно истории диктовок: просмотр, копирование, вставка и повтор.

История читается из того же файла, что пишет демон (`data/history`). Кнопка
«Повторить» просит демон распознать сохранённый WAV другим движком — это
единственное действие, которое требует движка, поэтому оно уходит в фоновый
поток, а окно остаётся живым.
"""
from __future__ import annotations

import threading
import tkinter as tk
from datetime import datetime

from .. import insert
from ..history import open_history
from . import theme as T


def _when(ts: str) -> str:
    try:
        moment = datetime.fromisoformat(ts)
    except (TypeError, ValueError):
        return "—"
    today = datetime.now().astimezone().date()
    if moment.date() == today:
        return moment.strftime("%H:%M")
    return moment.strftime("%d.%m %H:%M")


def _summary(entry: dict) -> str:
    engine = str(entry.get("engine") or "?")
    seconds = int(entry.get("audio_ms") or 0) // 1000
    text = " ".join(str(entry.get("text") or "").split())
    if len(text) > 70:
        text = text[:70] + "…"
    mark = "" if entry.get("inserted", True) else " · не вставлено"
    return f"{_when(entry.get('ts', ''))} · {engine} · {seconds} с{mark} — {text}"


class HistoryDialog:
    def __init__(self, parent, theme: T.Theme, retry=None, on_close=None, cfg=None) -> None:
        self.theme = theme
        self.retry = retry
        self.on_close = on_close
        self.cfg = cfg or {}
        p = theme.p
        self.history = open_history()
        self._rows: list[dict] = []
        self._busy = False

        self.window = window = tk.Toplevel(parent)
        window.withdraw()
        window.title("История диктовок")
        window.configure(bg=T.PAGE)
        window.protocol("WM_DELETE_WINDOW", self.close)
        window.transient(parent)
        self._icon = T.app_icon()
        if self._icon is not None:
            try:
                window.iconphoto(False, self._icon)
            except tk.TclError:
                pass

        pad = p(14)
        self._list_font = ("Golos Text", -13)

        top = tk.Frame(window, bg=T.PAGE)
        top.pack(fill="both", expand=True, padx=pad, pady=(pad, 0))
        frame = tk.Frame(top, bg=T.FIELD_BG, highlightthickness=1,
                         highlightbackground=T.FIELD_BORDER)
        frame.pack(fill="both", expand=True)
        scroll = tk.Scrollbar(frame, orient="vertical")
        self.listbox = tk.Listbox(
            frame, activestyle="none", relief="flat", bd=0, bg=T.FIELD_BG, fg=T.TEXT,
            selectbackground=T.ACCENT, selectforeground="#FFFFFF",
            font=self._list_font, yscrollcommand=scroll.set,
        )
        scroll.configure(command=self.listbox.yview)
        scroll.pack(side="right", fill="y")
        self.listbox.pack(side="left", fill="both", expand=True)
        self.listbox.bind("<<ListboxSelect>>", lambda e: self._show_selected())
        self.listbox.bind("<Double-Button-1>", lambda e: self._copy())

        self.preview = tk.Text(
            window, height=6, wrap="word", relief="flat", bd=0, bg=T.FIELD_BG,
            fg=T.TEXT, font=self._list_font, padx=p(10), pady=p(8),
            highlightthickness=1, highlightbackground=T.FIELD_BORDER,
        )
        self.preview.pack(fill="x", padx=pad, pady=(p(8), 0))

        self.status = theme.label(window, "", muted=True)
        self.status.pack(fill="x", padx=pad, pady=(p(6), 0))

        row = tk.Frame(window, bg=T.PAGE)
        row.pack(fill="x", padx=pad, pady=(p(8), p(12)))
        T.Button(row, theme, "Вставить", self._insert, primary=True).pack(side="left")
        T.Button(row, theme, "Копировать", self._copy, outline=True).pack(
            side="left", padx=(p(6), 0))
        self.btn_gigaam = T.Button(row, theme, "Повторить GigaAM", self._retry_gigaam,
                                   outline=True)
        self.btn_gigaam.pack(side="left", padx=(p(6), 0))
        self.btn_whisper = T.Button(row, theme, "Повторить whisper", self._retry_whisper,
                                    outline=True)
        self.btn_whisper.pack(side="left", padx=(p(6), 0))
        T.Button(row, theme, "Удалить", self._delete, outline=True).pack(
            side="left", padx=(p(6), 0))
        T.Button(row, theme, "Закрыть", self.close).pack(side="right")
        if self.retry is None:
            self.btn_gigaam.set_enabled(False)
            self.btn_whisper.set_enabled(False)

        self._reload()
        window.update_idletasks()
        self._place(p(760), p(560))
        window.deiconify()
        try:
            window.grab_set()
        except tk.TclError:
            pass

    def _place(self, width: int, height: int) -> None:
        parent = self.window.master
        try:
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
        except tk.TclError:
            px = py = pw = ph = 0
        self.window.geometry(
            f"{width}x{height}+{max(0, px + (pw - width) // 2)}+{max(0, py + (ph - height) // 2)}"
        )

    # --- данные ------------------------------------------------------------

    def _reload(self):
        self._rows = self.history.entries()
        self.listbox.delete(0, "end")
        for entry in self._rows:
            self.listbox.insert("end", _summary(entry))
        if not self._rows:
            self.status.configure(text="Пока пусто: скажите фразу, и она появится здесь.")
            self.preview.delete("1.0", "end")
        else:
            self.status.configure(text="Выберите запись, чтобы увидеть текст целиком.")
            self.listbox.selection_set(0)
            self._show_selected()

    def _selected(self) -> dict | None:
        sel = self.listbox.curselection()
        if not sel or sel[0] >= len(self._rows):
            return None
        return self._rows[sel[0]]

    def _show_selected(self):
        entry = self._selected()
        if entry is None:
            return
        self.preview.delete("1.0", "end")
        self.preview.insert("1.0", str(entry.get("text") or ""))

    # --- действия ----------------------------------------------------------

    def _entry_text(self) -> str:
        entry = self._selected()
        if entry is not None:
            return str(entry.get("text") or "")
        return self.preview.get("1.0", "end").strip()

    def _copy(self):
        text = self._entry_text()
        if not text:
            return
        if insert.set_clipboard_text(text):
            self.status.configure(text="Скопировано в буфер обмена.")

    def _insert(self):
        text = self._entry_text()
        if not text:
            return
        ui = self.cfg.get("ui", {}) if isinstance(self.cfg, dict) else {}
        ok = insert.insert_text(
            text,
            mode=ui.get("insert_mode", "auto"),
            paste_delay_ms=int(ui.get("paste_delay_ms", 150)),
            trailing_space=bool(ui.get("trailing_space", True)),
        )
        self.status.configure(text="Вставлено в активное окно." if ok else
                              "Не удалось вставить — текст остался в буфере.")

    def _delete(self):
        entry = self._selected()
        if entry is None:
            return
        if self.history.delete(str(entry.get("id"))):
            self.status.configure(text="Запись удалена.")
            self._reload()

    def _retry(self, engine: str):
        entry = self._selected()
        if entry is None or self.retry is None or self._busy:
            return
        self._busy = True
        self.btn_gigaam.set_enabled(False)
        self.btn_whisper.set_enabled(False)
        self.status.configure(text=f"Распознаю заново через {engine}…")
        entry_id = str(entry.get("id"))

        def work():
            try:
                result = self.retry(entry_id, engine)
            except Exception as e:  # noqa: BLE001 - окно не должно падать
                result = {"error": f"{type(e).__name__}: {e}"}
            self.window.after(0, lambda: self._retry_done(result))

        threading.Thread(target=work, daemon=True).start()

    def _retry_done(self, result: dict):
        self._busy = False
        self.btn_gigaam.set_enabled(True)
        self.btn_whisper.set_enabled(True)
        if not isinstance(result, dict) or result.get("error"):
            reason = (result or {}).get("error") if isinstance(result, dict) else "неизвестно"
            self.status.configure(text=f"Повтор не удался: {reason}")
            return
        text = str(result.get("text") or "")
        self.preview.delete("1.0", "end")
        self.preview.insert("1.0", text)
        self.status.configure(
            text=f"Распознано заново ({result.get('engine', '?')}): можно вставить или скопировать."
        )

    def _retry_gigaam(self):
        self._retry("gigaam")

    def _retry_whisper(self):
        self._retry("whisper")

    def close(self):
        try:
            self.window.grab_release()
        except tk.TclError:
            pass
        self.window.destroy()
        if self.on_close is not None:
            self.on_close()
