"""Окно «Словарь и сниппеты»: свои названия, замены и короткие фразы.

Работает с копией `cleanup` из окна настроек: изменения попадают в демон только
после кнопки «Сохранить», как и остальные настройки. Окно модальное: пока оно
открыто, настройки не закроются случайно.
"""
from __future__ import annotations

import tkinter as tk

from . import theme as T


def _split_import(text: str) -> list[str]:
    """Разбор вставленного списка: запятые, переводы строк, точки с запятой."""
    out: list[str] = []
    for chunk in text.replace(";", "\n").replace(",", "\n").splitlines():
        word = chunk.strip()
        if word and word not in out:
            out.append(word)
    return out


class WordsDialog:
    def __init__(self, parent, theme: T.Theme, cleanup: dict, on_close=None) -> None:
        self.theme = theme
        self.cleanup = cleanup
        self.on_close = on_close
        p = theme.p
        self.terms: list[str] = [str(t) for t in (cleanup.get("terms") or [])]
        self.fixes: dict[str, str] = dict(cleanup.get("fixes") or {})
        self.snippets: dict[str, str] = dict(cleanup.get("snippets") or {})
        self._snippet_edit: str | None = None

        self.window = window = tk.Toplevel(parent)
        window.withdraw()
        window.title("Словарь и сниппеты")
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

        self._pad = p(16)
        width = p(620)
        self._list_font = (theme.font_name if hasattr(theme, "font_name") else "Golos Text", -13)
        self._text_w = width - 2 * self._pad - p(30) - p(14)  # ширина текста в карточке

        # Секции живут в прокручиваемой области: на низком экране или при
        # крупном масштабе окно не вылезет за рабочую область.
        area = tk.Frame(window, bg=T.PAGE)
        area.pack(fill="both", expand=True, padx=self._pad, pady=(p(4), 0))
        self.canvas = canvas = tk.Canvas(area, bg=T.PAGE, bd=0, highlightthickness=0,
                                         width=width, height=p(200))
        bar = tk.Scrollbar(area, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        self.body = body = tk.Frame(canvas, bg=T.PAGE)
        self._body_id = canvas.create_window((0, 0), window=body, anchor="n")
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(self._body_id, width=e.width))
        body.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        window.bind("<MouseWheel>", lambda e: canvas.yview_scroll(-1 if e.delta > 0 else 1, "units"))

        self.terms_box = self._section(
            "Свои названия",
            "Подсказка распознавателю: имена, проекты, термины. В отличие от замены, "
            "текст не меняется — модель просто знает слово.",
            height=p(96),
        )
        self.theme.label(self.terms_box, "Название", muted=True).pack(anchor="w", pady=(p(6), 0))
        self.terms_entry = self._entry(self.terms_box)
        self.terms_entry.pack(fill="x", pady=(p(2), p(6)))
        self.terms_list = self._list(self.terms_box, height=p(80))
        self.terms_list.bind("<<ListboxSelect>>", lambda e: self._pick_term())
        row = tk.Frame(self.terms_box, bg=T.CARD)
        row.pack(fill="x", pady=(p(6), 0))
        T.Button(row, theme, "Добавить", self._add_term, primary=True).pack(side="left")
        T.Button(row, theme, "Удалить", self._del_term, outline=True, bg=T.CARD).pack(
            side="left", padx=(p(6), 0))
        T.Button(row, theme, "Импорт списком", self._import_terms, outline=True,
                 bg=T.CARD).pack(side="right")

        self.fixes_box = self._section(
            "Замены",
            "«Как слышится» → «как писать». Работает важнее встроенного словаря.",
            height=p(96),
        )
        fix_row = tk.Frame(self.fixes_box, bg=T.CARD)
        fix_row.pack(fill="x", pady=(p(6), p(6)))
        fix_row.columnconfigure(0, weight=1)
        fix_row.columnconfigure(1, weight=1)
        self.theme.label(fix_row, "как слышится", muted=True).grid(
            row=0, column=0, sticky="w", padx=(0, p(8)))
        self.theme.label(fix_row, "как писать", muted=True).grid(row=0, column=1, sticky="w")
        self.fix_from = self._entry(fix_row, "как слышится")
        self.fix_from.grid(row=1, column=0, sticky="ew", padx=(0, p(8)))
        self.fix_to = self._entry(fix_row, "как писать")
        self.fix_to.grid(row=1, column=1, sticky="ew")
        self.fixes_list = self._list(self.fixes_box, height=p(80))
        self.fixes_list.bind("<<ListboxSelect>>", lambda e: self._pick_fix())
        row = tk.Frame(self.fixes_box, bg=T.CARD)
        row.pack(fill="x", pady=(p(6), 0))
        T.Button(row, theme, "Добавить", self._add_fix, primary=True).pack(side="left")
        T.Button(row, theme, "Удалить", self._del_fix, outline=True, bg=T.CARD).pack(
            side="left", padx=(p(6), 0))

        self.snip_box = self._section(
            "Сниппеты",
            "Короткая фраза → длинный текст. Переменные: {{date}}, {{time}}, "
            "{{weekday}}, {{clipboard}}, {{name}}.",
            height=p(110),
        )
        self.theme.label(self.snip_box, "Фраза-триггер, например «мой адрес»", muted=True).pack(
            anchor="w", pady=(p(6), 0))
        self.snip_trigger = self._entry(self.snip_box)
        self.snip_trigger.pack(fill="x", pady=(p(2), p(6)))
        self.theme.label(self.snip_box, "Что вставлять", muted=True).pack(anchor="w")
        self.snip_text = tk.Text(
            self.snip_box, height=3, wrap="word", relief="flat", bd=0,
            bg=T.FIELD_BG, fg=T.TEXT, insertbackground=T.TEXT,
            highlightthickness=1, highlightbackground=T.FIELD_BORDER,
            highlightcolor=T.ACCENT, font=self._list_font, padx=p(8), pady=p(6),
        )
        self.snip_text.pack(fill="x")
        self.snips_list = self._list(self.snip_box, height=p(60))
        self.snips_list.bind("<<ListboxSelect>>", lambda e: self._pick_snippet())
        row = tk.Frame(self.snip_box, bg=T.CARD)
        row.pack(fill="x", pady=(p(6), 0))
        T.Button(row, theme, "Добавить", self._add_snippet, primary=True).pack(side="left")
        T.Button(row, theme, "Удалить", self._del_snippet, outline=True, bg=T.CARD).pack(
            side="left", padx=(p(6), 0))
        T.Button(row, theme, "Очистить поле", self._clear_snippet, outline=True,
                 bg=T.CARD).pack(side="right")

        foot = tk.Frame(window, bg=T.PAGE)
        foot.pack(fill="x", padx=self._pad, pady=(0, p(12)))
        T.Button(foot, theme, "Готово", self.close, primary=True).pack(side="right")
        theme.label(foot, "Изменения применятся после «Сохранить» в настройках.",
                    muted=True).pack(side="left")

        self._refresh()
        window.update_idletasks()
        bounds = self.canvas.bbox("all")
        need = (bounds[3] if bounds else p(600)) + p(84)  # запас под нижнюю кнопку
        self._place(width, need)
        window.deiconify()
        try:
            window.grab_set()
        except tk.TclError:
            pass

    # --- общие элементы ----------------------------------------------------

    def _section(self, title: str, note: str, height: int):
        p = self.theme.p
        box = tk.Frame(self.body, bg=T.CARD, highlightthickness=1,
                       highlightbackground=T.CARD_BORDER)
        box.pack(fill="x", padx=self._pad, pady=(p(10), 0))
        inner = tk.Frame(box, bg=T.CARD)
        inner.pack(fill="both", expand=True, padx=p(14), pady=p(12))
        head = tk.Frame(inner, bg=T.CARD)
        head.pack(fill="x")
        tk.Label(head, text=title, bg=T.CARD, fg=T.TEXT,
                 font=(self._list_font[0], -15, "bold")).pack(side="left")
        tk.Label(inner, text=note, bg=T.CARD, fg=T.MUTED, justify="left",
                 wraplength=self._text_w, font=self._list_font).pack(
            fill="x", pady=(p(4), 0))
        return inner

    def _entry(self, parent, placeholder: str = ""):
        p = self.theme.p
        entry = tk.Entry(parent, relief="flat", bd=0, bg=T.FIELD_BG, fg=T.TEXT,
                         insertbackground=T.TEXT, highlightthickness=1,
                         highlightbackground=T.FIELD_BORDER, highlightcolor=T.ACCENT,
                         font=self._list_font)
        entry.configure(highlightcolor=T.ACCENT)
        entry._placeholder = placeholder  # noqa: SLF001 - подсказка внутри поля
        return entry

    def _list(self, parent, height: int):
        p = self.theme.p
        frame = tk.Frame(parent, bg=T.FIELD_BG, highlightthickness=1,
                         highlightbackground=T.FIELD_BORDER)
        scroll = tk.Scrollbar(frame, orient="vertical")
        box = tk.Listbox(
            frame, height=max(2, height // p(20)), activestyle="none",
            relief="flat", bd=0, bg=T.FIELD_BG, fg=T.TEXT,
            selectbackground=T.ACCENT, selectforeground="#FFFFFF",
            font=self._list_font, yscrollcommand=scroll.set,
        )
        scroll.configure(command=box.yview)
        scroll.pack(side="right", fill="y")
        box.pack(side="left", fill="both", expand=True)
        frame.pack(fill="both", expand=True, pady=(p(6), 0))
        box._frame = frame  # noqa: SLF001 - прячем рамку вместе с полем
        return box

    def _place(self, width: int, height: int) -> None:
        area = T.work_area()
        if area:
            width = min(width, area[2] - area[0] - 40)
            height = min(height, area[3] - area[1] - 40)
        parent = self.window.master
        try:
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
        except tk.TclError:
            px = py = 0
            pw = ph = 0
        x = max(0, px + (pw - width) // 2)
        y = max(0, py + (ph - height) // 2)
        self.window.geometry(f"{width}x{height}+{x}+{y}")

    # --- названия ----------------------------------------------------------

    def _pick_term(self):
        sel = self.terms_list.curselection()
        if sel:
            self.terms_entry.delete(0, "end")
            self.terms_entry.insert(0, self.terms[sel[0]])

    def _add_term(self):
        word = self.terms_entry.get().strip()
        if not word:
            return
        sel = self.terms_list.curselection()
        if sel:
            self.terms[sel[0]] = word
        elif word not in self.terms:
            self.terms.append(word)
        self.terms_entry.delete(0, "end")
        self._refresh_terms()

    def _del_term(self):
        sel = self.terms_list.curselection()
        if sel:
            del self.terms[sel[0]]
            self._refresh_terms()

    def _import_terms(self):
        text = self._clipboard()
        added = 0
        for word in _split_import(text):
            if word not in self.terms:
                self.terms.append(word)
                added += 1
        if added:
            self._refresh_terms()

    # --- замены ------------------------------------------------------------

    def _pick_fix(self):
        sel = self.fixes_list.curselection()
        if not sel:
            return
        key = list(self.fixes)[sel[0]]
        self.fix_from.delete(0, "end")
        self.fix_from.insert(0, key)
        self.fix_to.delete(0, "end")
        self.fix_to.insert(0, self.fixes[key])

    def _add_fix(self):
        key = self.fix_from.get().strip()
        value = self.fix_to.get().strip()
        if not key or not value:
            return
        sel = self.fixes_list.curselection()
        if sel:
            old = list(self.fixes)[sel[0]]
            if old != key:
                del self.fixes[old]
        self.fixes[key] = value
        self.fix_from.delete(0, "end")
        self.fix_to.delete(0, "end")
        self._refresh_fixes()

    def _del_fix(self):
        sel = self.fixes_list.curselection()
        if sel:
            del self.fixes[list(self.fixes)[sel[0]]]
            self._refresh_fixes()

    # --- сниппеты ----------------------------------------------------------

    def _pick_snippet(self):
        sel = self.snips_list.curselection()
        if not sel:
            return
        self._snippet_edit = list(self.snippets)[sel[0]]
        self.snip_trigger.delete(0, "end")
        self.snip_trigger.insert(0, self._snippet_edit)
        self.snip_text.delete("1.0", "end")
        self.snip_text.insert("1.0", self.snippets[self._snippet_edit])

    def _add_snippet(self):
        trigger = self.snip_trigger.get().strip()
        text = self.snip_text.get("1.0", "end").strip()
        if not trigger or not text:
            return
        if self._snippet_edit and self._snippet_edit != trigger:
            self.snippets.pop(self._snippet_edit, None)
        self.snippets[trigger] = text
        self._snippet_edit = trigger
        self._refresh_snips()

    def _del_snippet(self):
        sel = self.snips_list.curselection()
        if sel:
            del self.snippets[list(self.snippets)[sel[0]]]
            self._snippet_edit = None
            self._refresh_snips()

    def _clear_snippet(self):
        self._snippet_edit = None
        self.snip_trigger.delete(0, "end")
        self.snip_text.delete("1.0", "end")

    # --- отрисовка ---------------------------------------------------------

    def _refresh(self):
        self._refresh_terms()
        self._refresh_fixes()
        self._refresh_snips()

    def _refresh_terms(self):
        self.terms_list.delete(0, "end")
        for word in self.terms:
            self.terms_list.insert("end", word)

    def _refresh_fixes(self):
        self.fixes_list.delete(0, "end")
        for key, value in self.fixes.items():
            self.fixes_list.insert("end", f"{key} → {value}")

    def _refresh_snips(self):
        self.snips_list.delete(0, "end")
        for trigger, text in self.snippets.items():
            short = text.replace("\n", " ")[:60]
            self.snips_list.insert("end", f"{trigger} → {short}")

    def _clipboard(self) -> str:
        try:
            return self.window.clipboard_get() or ""
        except tk.TclError:
            return ""

    def close(self):
        # Складываем правленые списки обратно в копию настроек.
        self.cleanup["terms"] = list(self.terms)
        self.cleanup["fixes"] = dict(self.fixes)
        self.cleanup["snippets"] = dict(self.snippets)
        try:
            self.window.grab_release()
        except tk.TclError:
            pass
        self.window.destroy()
        if self.on_close is not None:
            self.on_close()
