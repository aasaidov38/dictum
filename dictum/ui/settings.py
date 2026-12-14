"""Окно настроек и временный захват горячей клавиши."""

from __future__ import annotations

import logging
import time
import tkinter as tk
from copy import deepcopy
from tkinter import ttk

from .. import languages
from . import theme as T
from .keys import MODIFIERS, capture_key, display_name, is_altgr_pair

LOG = logging.getLogger(__name__)

MODE_HINTS = {
    "auto": "Держите клавишу, пока говорите, или нажмите дважды для режима без рук.",
    "hold": "Говорите, пока клавиша нажата.",
    "toggle": "Одно нажатие начинает запись, второе — останавливает.",
}

WIDGET_SIZES = {"compact": "Маленький", "normal": "Обычный"}

# Заметки релиза в карточке не должны растягивать окно на пол-экрана.
NOTES_LIMIT = 600


def update_status(info: dict) -> str:
    """Строка статуса по результату проверки (словарь из daemon.check_updates).

    Отдельной чистой функцией: текст проверяется тестами без Tk и дисплея.
    """
    from .. import update

    if info.get("error"):
        return str(info["error"])
    if not info.get("available"):
        return "Новых версий нет"
    version = info.get("version") or "?"
    if info.get("needs_installer"):
        return f"Доступна версия {version} — нужен установщик"
    size = int(info.get("bytes") or 0)
    if size:
        return f"Доступна версия {version} (объём обновления {update.human_bytes(size)})"
    return f"Доступна версия {version}"


def update_notes(info: dict) -> str:
    """Заметки релиза плюс пояснение плана (например, про веса моделей)."""
    parts = [str(info.get("notes") or "").strip(), str(info.get("note") or "").strip()]
    text = "\n".join(part for part in parts if part)
    if len(text) > NOTES_LIMIT:
        text = text[:NOTES_LIMIT].rstrip() + "…"
    return text


def progress_text(phase: str, done: int, total: int) -> str:
    from .. import update

    if phase == "unpack":
        return "Распаковываю…"
    if total:
        return f"Скачано {update.human_bytes(done)} из {update.human_bytes(total)}"
    return f"Скачано {update.human_bytes(done)}"


class Settings:
    def __init__(self, root, cfg, actions, on_close, quit_label=False):
        from .. import autostart
        from ..audio import list_input_devices
        from ..config import input_device

        self.cfg, self.actions, self.on_close = cfg, actions, on_close
        self.hotkey = cfg["ui"].get("hotkey") or "alt_r"
        self.capturing = False
        self.held = []
        self.pending = None
        self._last_press = 0.0
        self._capture_is_translate = False
        self._mic_test = None
        self._words_dialog = None
        self.window = window = tk.Toplevel(root)
        window.withdraw()
        self.theme = theme = T.Theme(window)
        self.scale = theme.scale
        p = theme.p
        window.title("Настройки Dictum")
        window.configure(bg=T.PAGE)
        window.resizable(False, False)
        window.protocol("WM_DELETE_WINDOW", self.close)
        theme.apply_ttk()
        self._icon = T.app_icon()
        if self._icon is not None:
            try:
                window.iconphoto(True, self._icon)
            except tk.TclError:
                pass

        width = p(560)
        page = p(T.PAGE_PAD)
        # Жёлоб под полосу прокрутки держим постоянным: карточки не меняют ширину,
        # когда полоса появляется, поэтому текст не переливается.
        gutter = p(12)
        card_w = width - 2 * page - 2 * gutter
        inner_w = card_w - 2 * p(T.CARD_PAD)
        self._width, self._card_w = width, card_w
        self._viewport = 0
        self._placed = False
        self._x = self._y = 0
        self.cards = []
        ui = cfg["ui"]

        self._head = self._header(window)

        # Кнопки прижаты к низу окна: прокручиваются только карточки.
        self._foot = footer = tk.Frame(window, bg=T.PAGE)
        footer.pack(side="bottom", fill="x", padx=page, pady=(p(8), p(10)))

        # На маленьком экране или при крупном масштабе карточки не помещаются
        # в рабочую область — тогда прокручивается только их список.
        area = tk.Frame(window, bg=T.PAGE)
        area.pack(fill="both", expand=True, padx=page, pady=(p(6), 0))
        self.scroll = canvas = tk.Canvas(area, bg=T.PAGE, bd=0, highlightthickness=0,
                                         width=card_w + 2 * gutter, height=p(200))
        canvas.pack(side="left", fill="both", expand=True)
        self.bar = ttk.Scrollbar(area, orient="vertical", command=canvas.yview,
                                 style="Dictum.Vertical.TScrollbar")
        self._bar_shown = False
        canvas.configure(yscrollcommand=self._scrollbar_moved)
        self.body = body = tk.Frame(canvas, bg=T.PAGE)
        self._body_id = canvas.create_window((0, 0), window=body, anchor="n", width=card_w)
        canvas.bind("<Configure>", self._centre_body)
        window.bind("<MouseWheel>", self._wheel)
        body.bind("<Configure>", lambda e: window.after_idle(self._fit))

        def card(title):
            c = T.Card(body, theme, card_w, title)
            c.pack(pady=(0, p(T.CARD_GAP)))
            self.cards.append(c)
            return c.body

        # --- Горячая клавиша ---
        box = card("Горячая клавиша")
        row = tk.Frame(box, bg=T.CARD)
        row.pack(fill="x")
        self.key_name = tk.StringVar(window, display_name(self.hotkey))
        self.change = T.Button(row, theme, "Изменить…", self._begin_capture, outline=True, bg=T.CARD)
        self.change.pack(side="right")
        T.Chip(row, theme, self.key_name, inner_w - self.change.w - p(10)).pack(side="left")
        # Строка подсказки появляется только с текстом: пустое место в карточке не копим.
        self.hint = T.Hint(box, theme, wraplength=inner_w)

        # --- Режим записи ---
        box = card("Как включать запись")
        self.mode = tk.StringVar(window, ui.get("mode", "auto"))
        T.Segmented(box, theme, self.mode, (
            ("auto", "Авто (удержание или двойное нажатие)"),
            ("hold", "Удержание"),
            ("toggle", "Переключатель"),
        ), inner_w).pack()
        self.mode_hint = theme.label(box, muted=True, wraplength=inner_w)
        self.mode_hint.pack(fill="x", pady=(p(6), 0))
        self.mode.trace_add("write", lambda *a: self._mode_changed())
        self._mode_changed()

        # --- Поведение ---
        box = card("Поведение")
        self.flags = {}
        # Автозапуск — состояние реестра, а не только конфига: если запись
        # удалили вручную, галочка не должна врать.
        try:
            autostart_on = autostart.enabled()
        except OSError:
            autostart_on = bool(ui.get("autostart", False))
        for key, label in (("tray", "Значок в трее"), ("overlay", "Виджет на экране"),
                           ("autostart", "Запускать при включении компьютера"),
                           ("sounds", "Звуковые сигналы"), ("trailing_space", "Пробел после вставки")):
            initial = autostart_on if key == "autostart" else ui.get(key, True)
            self.flags[key] = var = tk.BooleanVar(window, initial)
            line = tk.Frame(box, bg=T.CARD, cursor="hand2")
            line.pack(fill="x", pady=p(2))
            switch = T.Switch(line, theme, var)
            switch.pack(side="right")
            name = theme.label(line, label, cursor="hand2")
            name.pack(side="left", fill="x", expand=True)
            name.bind("<Button-1>", lambda e, s=switch: s.toggle())
            line.bind("<Button-1>", lambda e, s=switch: s.toggle())

        size_row = tk.Frame(box, bg=T.CARD)
        size_row.pack(fill="x", pady=(p(8), 0))
        size_row.columnconfigure(1, weight=1)
        self.widget_size = self._choice(
            size_row, 0, "Размер виджета", WIDGET_SIZES,
            ui.get("widget_size") if ui.get("widget_size") in WIDGET_SIZES else "compact")
        theme.label(box, "Пробел отделяет следующие слова от вставленной фразы.", muted=True,
                    wraplength=inner_w).pack(fill="x", pady=(p(6), 0))

        # --- Распознавание ---
        selected = input_device(cfg)
        microphones = {None: "Системный по умолчанию"}
        try:
            microphones.update({dev["index"]: f'{dev["name"]} [{dev["index"]}]'
                                for dev in list_input_devices()})
        except Exception:
            self.hint.configure(text="Не удалось получить список микрофонов.")
        if selected not in microphones:
            microphones[selected] = f"Сохранённое устройство ({selected})"
        self._mic_names = microphones
        box = tk.Frame(card("Распознавание"), bg=T.CARD)
        box.pack(fill="x")
        box.columnconfigure(1, weight=1)
        self.mic = self._choice(box, 0, "Микрофон", microphones, selected)
        self.insert = self._choice(box, 1, "Вставка", {
            "auto": "Авто", "paste": "Вставка буфером", "type": "Посимвольно",
        }, ui.get("insert_mode", "auto"))
        self.punctuation = self._choice(box, 2, "Пунктуация", {
            "auto": "Авто", "off": "Выключено",
        }, cfg.get("cleanup", {}).get("punctuate", "auto"))
        self.language = self._choice(box, 3, "Язык", languages.labels(),
                                     languages.normalize(cfg.get("stt", {}).get("language", "ru"), "ru"))
        self.language[0].combo.bind(
            "<<ComboboxSelected>>", lambda e: self._update_engine_hint(), add="+")

        # Модель распознавания: в памяти держим только выбранную. «Авто» —
        # цепочка GigaAM -> Whisper, но и она загружает движки по одному.
        engine_row = tk.Frame(box, bg=T.CARD)
        engine_row.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(p(10), 0))
        theme.label(engine_row, "Модель распознавания").pack(anchor="w")
        self.engine = tk.StringVar(window, cfg.get("stt", {}).get("engine", "auto"))
        T.Segmented(engine_row, theme, self.engine, (
            ("auto", "Авто"),
            ("gigaam", "GigaAM"),
            ("whisper", "Whisper"),
        ), inner_w).pack(anchor="w", pady=(p(6), 0))
        self._engine_hint = theme.label(box, "", muted=True, wraplength=inner_w)
        self._engine_hint.grid(row=5, column=0, columnspan=2, sticky="w", pady=(p(6), 0))
        self.engine.trace_add("write", lambda *a: self._update_engine_hint())
        self._update_engine_hint()

        # --- Текст ---
        box = card("Текст")
        self.text_flags = {}
        cleanup_cfg = cfg.get("cleanup", {})
        # Словарь и сниппеты правятся в отдельном окне и попадают в конфиг
        # только по кнопке «Сохранить», как и остальные настройки.
        self._words_cleanup = {
            key: deepcopy(cleanup_cfg.get(key) or ({} if key != "terms" else []))
            for key in ("terms", "fixes", "snippets")
        }
        for key, label, explanation in (
            ("glossary", "Английские названия по-своему",
             "гитхаб → GitHub, докер → Docker, жира → Jira, нжинкс → Nginx"),
            ("structure", "Перечисления — списком",
             "«первое… второе… третье» превращается в пункты с дефисами"),
        ):
            self.text_flags[key] = var = tk.BooleanVar(window, bool(cleanup_cfg.get(key, True)))
            line = tk.Frame(box, bg=T.CARD, cursor="hand2")
            line.pack(fill="x", pady=p(2))
            switch = T.Switch(line, theme, var)
            switch.pack(side="right")
            name = theme.label(line, label, cursor="hand2")
            name.pack(side="left", fill="x", expand=True)
            name.bind("<Button-1>", lambda e, s=switch: s.toggle())
            line.bind("<Button-1>", lambda e, s=switch: s.toggle())
            theme.label(box, explanation, muted=True, wraplength=inner_w).pack(
                fill="x", pady=(0, p(8)))

        words_row = tk.Frame(box, bg=T.CARD)
        words_row.pack(fill="x", pady=(p(2), p(8)))
        T.Button(words_row, theme, "Словарь и сниппеты…", self.open_words,
                 outline=True, bg=T.CARD).pack(side="left")
        self.words_count = theme.label(words_row, "", muted=True)
        self.words_count.pack(side="left", padx=(p(10), 0))
        self._update_words_count()

        # --- Перевод ---
        box = card("Перевод")
        tr_cfg = cfg.get("translate", {}) or {}
        self.translate_on = tk.BooleanVar(window, bool(tr_cfg.get("enabled", False)))
        line = tk.Frame(box, bg=T.CARD, cursor="hand2")
        line.pack(fill="x", pady=p(2))
        sw = T.Switch(line, theme, self.translate_on)
        sw.pack(side="right")
        name = theme.label(line, "Переводить по отдельной клавише", cursor="hand2")
        name.pack(side="left", fill="x", expand=True)
        name.bind("<Button-1>", lambda e, s=sw: s.toggle())
        line.bind("<Button-1>", lambda e, s=sw: s.toggle())

        lang_row = tk.Frame(box, bg=T.CARD)
        lang_row.pack(fill="x", pady=(p(8), 0))
        lang_row.columnconfigure(1, weight=1)
        self.translate_lang = self._choice(
            lang_row, 0, "Язык перевода", languages.labels(),
            languages.normalize(tr_cfg.get("target")))
        theme.label(box, "Клавиша перевода").pack(anchor="w", pady=(p(8), p(4)))
        row = tk.Frame(box, bg=T.CARD)
        row.pack(fill="x")
        self.translate_hotkey = str(tr_cfg.get("hotkey") or "ctrl_r") or "ctrl_r"
        self.translate_key_name = tk.StringVar(window, display_name(self.translate_hotkey))
        self.translate_change = T.Button(
            row, theme, "Изменить…", lambda: self._begin_capture(True), outline=True, bg=T.CARD)
        self.translate_change.pack(side="right")
        T.Chip(row, theme, self.translate_key_name,
               inner_w - self.translate_change.w - p(10)).pack(side="left")
        self.translate_hint = T.Hint(box, theme, wraplength=inner_w)
        theme.label(
            box,
            "Говорите по-русски — вставится перевод. Нужен подключённый профиль LLM "
            "с ключом; без него вставится исходный русский текст.",
            muted=True, wraplength=inner_w,
        ).pack(fill="x", pady=(p(6), 0))

        # --- Обновления ---
        self._upd_card = None
        self._upd_info: dict = {}
        self._upd_busy = ""  # "" | "check" | "install"
        self._upd_ready = False
        if actions.check_updates is not None:
            self._build_updates(card("Обновления"), inner_w)
            self._upd_card = self.cards[-1]

        # --- Кнопки ---
        T.Button(footer, theme, "Сохранить", self._save, primary=True).pack(side="right")
        T.Button(footer, theme, "Отмена", self.close).pack(side="right", padx=(0, p(6)))
        if actions.run_mic_test is not None:
            T.Button(footer, theme, "Проверить микрофон", self.open_mic_test,
                     outline=True).pack(side="left")
        if quit_label:
            # Без трея у приложения нет другого способа выйти: кнопка нужна.
            T.Button(footer, theme, "Выход", self._quit).pack(side="left", padx=(p(6), 0))

        window.update_idletasks()
        for c in self.cards:
            c.sync()
        window.update_idletasks()
        self._fit()
        # Карточка меняет высоту, когда появляется подсказка, — окно тянем за ней.
        for c in self.cards:
            c.bind("<Configure>", lambda e: window.after_idle(self._fit))
        T.round_window_corners(window)
        window.deiconify()
        # До показа рамка окна была оценена по системным метрикам: теперь она
        # известна точно, и окно можно подвинуть на пару пикселей.
        window.after_idle(self._fit)

    # --- геометрия окна ---------------------------------------------------

    def _max_height(self) -> int:
        """Предел клиентской высоты окна: рабочая область без панели задач.

        Из рабочей области вычитаем рамку с заголовком: Tk задаёт геометрию
        клиентской части, а на экране окно выше заданного на их толщину.
        """
        area = T.work_area()
        height = (area[3] - area[1]) if area else int(self.window.winfo_screenheight() * 0.94)
        _, frame_h = T.frame_extents(self.window)
        return max(self.theme.p(240), height - frame_h - self.theme.p(8))

    def _fit(self):
        """Подогнать окно под содержимое; если не влезает — оставить прокрутку."""
        try:
            for c in self.cards:
                c.sync()
            self.window.update_idletasks()
            # Всё, кроме самих карточек: шапка, кнопки и отступы.
            fixed = self.window.winfo_reqheight() - self.scroll.winfo_reqheight()
            body_h = self.body.winfo_reqheight()
            limit = self._max_height()
            # Если даже на минимум прокрутки места нет, режем и его: окно
            # обязано остаться на экране целиком, пусть список и станет ниже.
            room = limit - fixed
            floor = min(self.theme.p(80), max(self.theme.p(1), room))
            viewport = max(floor, min(body_h, room))
            if viewport != self._viewport:
                self._viewport = viewport
                self.scroll.configure(height=viewport)
                self.window.update_idletasks()
            height = min(fixed + viewport, limit)
            if abs(self.window.winfo_height() - height) > 1:
                if self._placed:
                    # Высоту меняем на месте: подсказка не должна двигать окно.
                    # Но низ окна держим над панелью задач.
                    y = self._clamp_y(height, self._y)
                    self.window.geometry(f"{self._width}x{height}+{self._x}+{y}")
                else:
                    self._place(height)
                    self._placed = True
            self._scroll_region()
        except tk.TclError:
            pass

    def _place(self, height: int) -> None:
        """Поставить окно по центру рабочей области, не залезая под панель задач."""
        area = T.work_area()
        left, top, right, bottom = area or (0, 0, self.window.winfo_screenwidth(),
                                            self.window.winfo_screenheight())
        frame_w, frame_h = T.frame_extents(self.window)
        self._x = left + max(0, (right - left - self._width - frame_w) // 2)
        self._y = top + max(0, (bottom - top - height - frame_h) // 2)
        self.window.geometry(f"{self._width}x{height}+{self._x}+{self._y}")

    def _clamp_y(self, height: int, y: int) -> int:
        """Не дать низу окна уехать за рабочую область."""
        area = T.work_area()
        if not area:
            return y
        _, frame_h = T.frame_extents(self.window)
        return max(area[1], min(y, area[3] - height - frame_h))

    def _scroll_region(self) -> None:
        self.scroll.configure(scrollregion=self.scroll.bbox("all"))

    def _centre_body(self, event) -> None:
        # Карточки по центру жёлоба: полоса прокрутки занимает правый край.
        self.scroll.coords(self._body_id, max(0, (event.width - self._card_w) // 2), 0)

    def _scrollbar_moved(self, first, last) -> None:
        fits = float(first) <= 0.0 and float(last) >= 1.0
        if not fits and not self._bar_shown:
            self._show_bar(True)
        elif fits and self._bar_shown:
            self._show_bar(False)
        self.bar.set(first, last)

    def _show_bar(self, visible: bool) -> None:
        """Показать или спрятать полосу прокрутки.

        Полоса лежит поверх жёлоба справа: её отсутствие не меняет ширину
        карточек, поэтому текст не переливается при прокрутке.
        """
        self._bar_shown = visible
        if visible:
            self.bar.place(relx=1.0, rely=0.0, relheight=1.0, anchor="ne",
                           width=self.theme.p(8))
        else:
            self.bar.place_forget()
            self.scroll.yview_moveto(0.0)

    def _wheel(self, event) -> None:
        if self.body.winfo_reqheight() > self._viewport:
            self.scroll.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def _header(self, parent):
        theme, p = self.theme, self.theme.p
        head = tk.Frame(parent, bg=T.PAGE)
        head.pack(fill="x", padx=p(T.PAGE_PAD), pady=(p(8), 0))
        T.make_logo(head, theme).pack(side="left", padx=(p(2), p(12)))
        text = tk.Frame(head, bg=T.PAGE)
        text.pack(side="left")
        theme.label(text, "Dictum", font=theme.title, bg=T.PAGE).pack(anchor="w")
        theme.label(text, "Диктовка по горячей клавише", muted=True, bg=T.PAGE).pack(anchor="w")
        return head

    # --- действия ---------------------------------------------------------

    def _mode_changed(self):
        self.mode_hint.configure(text=MODE_HINTS.get(self.mode.get(), ""))

    def _update_engine_hint(self):
        engine = self.engine.get()
        combo, langs = self.language
        lang = langs[combo.current()] if combo.current() >= 0 else "ru"
        text = ("В память попадает только выбранная модель. Авто — GigaAM, при сбое "
                "Whisper. GigaAM точнее на русском, Whisper стартует легче: ему не "
                "нужен torch.")
        if lang != "ru" and engine in ("auto", "gigaam"):
            text = ("GigaAM понимает только русский: для другого языка выберите Whisper, "
                    "иначе речь распознается неверно. " + text)
        self._engine_hint.configure(text=text)

    def _choice(self, box, row, title, choices, selected):
        p = self.theme.p
        self.theme.label(box, title).grid(row=row, column=0, sticky="w", padx=(0, p(16)),
                                          pady=p(2))
        select = T.Select(box, self.theme, list(choices.values()),
                          list(choices).index(selected) if selected in choices else 0)
        select.grid(row=row, column=1, sticky="ew", pady=p(2))
        return select, list(choices)

    def _begin_capture(self, translate: bool = False):
        self._capture_is_translate = bool(translate)
        self.actions.on_capture(True)
        self.capturing = True
        self._capture_button().set_enabled(False)
        self._capture_hint().configure(text="Нажмите клавишу или сочетание. Esc — отмена.")
        self.window.bind("<KeyPress>", self._press)
        self.window.bind("<KeyRelease>", self._release)
        self.window.bind("<FocusOut>", self._focus_out)
        self.window.focus_set()

    def _capture_button(self):
        return self.translate_change if self._capture_is_translate else self.change

    def _capture_hint(self):
        return self.translate_hint if self._capture_is_translate else self.hint

    def _focus_out(self, event):
        if event.widget is self.window:
            self._end_capture(False)

    def _press(self, event):
        if event.keysym == "Escape":
            self._end_capture(False)
            return "break"
        key = capture_key(event, allow_alphanumeric=bool(self.held))
        if key is None or key in self.held or self.pending is not None:
            return "break"
        now = time.monotonic()
        gap_ms = (now - self._last_press) * 1000.0
        self._last_press = now
        if key in MODIFIERS.values():
            if self.held:
                if is_altgr_pair(self.held, key, gap_ms):
                    # AltGr — это один правый Alt, а не Ctrl+Alt.
                    self.held = ["alt_r"]
                    self.pending = "alt_r"
                    return "break"
                self.pending = f"{self.held[0]}+{key}"
        else:
            self.pending = "+".join([*self.held, key])
            # Для Pause Windows может не прислать KeyRelease.
            if key == "pause":
                if not self.held:
                    self._end_capture(True)
                return "break"
        self.held.append(key)
        return "break"

    def _release(self, event):
        key = capture_key(event, allow_alphanumeric=True)
        if key in self.held:
            self.held.remove(key)
            if not self.held:
                self.pending = self.pending or key
                self._end_capture(True)
        return "break"

    def _end_capture(self, accept):
        if not self.capturing:
            return
        self.capturing = False
        for binding in ("<KeyPress>", "<KeyRelease>", "<FocusOut>"):
            self.window.unbind(binding)
        if accept:
            if self._capture_is_translate:
                self.translate_hotkey = self.pending
                self.translate_key_name.set(display_name(self.translate_hotkey))
            else:
                self.hotkey = self.pending
                self.key_name.set(display_name(self.hotkey))
        self.pending = None
        self.held.clear()
        self._last_press = 0.0
        self._capture_button().set_enabled(True)
        self._capture_hint().configure(text="")
        self.actions.on_capture(False)

    def _save(self):
        from ..config import set_input_device

        self._end_capture(False)
        cfg = deepcopy(self.cfg)
        combo, devices = self.mic
        cfg.setdefault("stt", {})
        set_input_device(cfg, devices[combo.current()])
        combo, modes = self.insert
        size_combo, sizes = self.widget_size
        flags = {key: var.get() for key, var in self.flags.items()}
        if not self._apply_autostart(flags["autostart"]):
            return
        cfg["ui"].update(hotkey=self.hotkey, mode=self.mode.get(),
                         insert_mode=modes[combo.current()],
                         widget_size=sizes[size_combo.current()], **flags)
        combo, modes = self.punctuation
        cfg.setdefault("cleanup", {})["punctuate"] = modes[combo.current()]
        cfg.setdefault("stt", {})["engine"] = self.engine.get()
        combo, langs = self.language
        cfg.setdefault("stt", {})["language"] = langs[combo.current()]
        tr_cfg = cfg.setdefault("translate", {})
        tr_cfg["enabled"] = bool(self.translate_on.get())
        tr_cfg["hotkey"] = self.translate_hotkey
        combo, langs = self.translate_lang
        tr_cfg["target"] = langs[combo.current()]
        cleanup = cfg.setdefault("cleanup", {})
        for key, var in self.text_flags.items():
            cleanup[key] = bool(var.get())
        for key in ("terms", "fixes", "snippets"):
            value = self._words_cleanup.get(key)
            cleanup[key] = deepcopy(value if value is not None else ({} if key != "terms" else []))
        self.actions.on_save(cfg)
        self.close()

    def _apply_autostart(self, want: bool) -> bool:
        """Пишет или снимает автозапуск в реестре. False — не вышло, окно не закрываем."""
        from .. import autostart

        try:
            if autostart.enabled() != want:
                autostart.set_enabled(want)
        except OSError as e:
            LOG.warning("автозапуск не изменён: %s", e)
            self.hint.configure(text=f"Автозапуск не изменён: {e}\n"
                                     "Настройки не сохранены — уберите галочку и сохраните ещё раз.")
            return False
        return True

    def open_mic_test(self):
        """Открыть окно проверки микрофона. Одно окно на настройки."""
        runner = self.actions.run_mic_test
        if runner is None:
            return
        if self._mic_test is not None:
            try:
                self._mic_test.window.deiconify()
                self._mic_test.window.lift()
                return
            except tk.TclError:
                self._mic_test = None
        from .mictest import MicTestDialog

        combo, devices = self.mic
        device = devices[combo.current()]
        name = self._mic_names.get(device, str(device))
        # Пишем именно тот микрофон, что выбран в списке (даже несохранённый):
        # имя в заголовке и устройство записи берутся из одного и того же элемента.
        self._mic_test = MicTestDialog(self.window, self.theme, runner, name, device=device,
                                       on_close=self._mic_test_closed)

    def _mic_test_closed(self):
        self._mic_test = None

    # --- словарь и сниппеты ------------------------------------------------

    def open_words(self):
        """Открыть окно словаря. Одно окно на настройки."""
        if self._words_dialog is not None:
            try:
                self._words_dialog.window.deiconify()
                self._words_dialog.window.lift()
                return
            except tk.TclError:
                self._words_dialog = None
        from .words import WordsDialog

        self._words_dialog = WordsDialog(self.window, self.theme, self._words_cleanup,
                                         on_close=self._words_closed)

    def _words_closed(self):
        self._words_dialog = None
        self._update_words_count()

    def _update_words_count(self):
        terms = self._words_cleanup.get("terms") or []
        fixes = self._words_cleanup.get("fixes") or {}
        snippets = self._words_cleanup.get("snippets") or {}
        self.words_count.configure(
            text=f"{len(terms)} названий · {len(fixes)} замен · {len(snippets)} сниппетов"
        )

    # --- обновления -------------------------------------------------------

    def _build_updates(self, box, inner_w):
        """Раздел «Обновления». Всё долгое идёт в потоках, здесь только виджеты."""
        from .. import update

        theme, p = self.theme, self.theme.p
        theme.label(box, f"Установлена версия {update.current_version()}").pack(fill="x")
        self._upd_status = theme.label(box, "", wraplength=inner_w)
        self._upd_status.pack(fill="x", pady=(p(4), 0))
        # Заметки: раскладкой занимается _upd_refresh, пустой текст места не берёт.
        self._upd_notes = theme.label(box, "", muted=True, wraplength=inner_w)

        # Полоса загрузки: самодельная, ttk.Progressbar в нашей теме выглядит чужим.
        self._upd_bar_w, bar_h = inner_w, p(6)
        self._upd_progress = tk.Frame(box, bg=T.CARD)
        self._upd_bar = tk.Canvas(self._upd_progress, width=inner_w, height=bar_h, bg=T.CARD,
                                  bd=0, highlightthickness=0)
        self._upd_bar.pack(fill="x", pady=(p(8), p(4)))
        self._upd_bar_h = bar_h
        self._upd_caption = theme.label(self._upd_progress, "", muted=True, wraplength=inner_w)
        self._upd_caption.pack(fill="x")

        self._upd_ready_row = tk.Frame(box, bg=T.CARD)
        theme.label(self._upd_ready_row, "Обновление готово. Перезапустить сейчас?").pack(
            fill="x", pady=(0, p(6)))
        ready_buttons = tk.Frame(self._upd_ready_row, bg=T.CARD)
        ready_buttons.pack(fill="x")
        T.Button(ready_buttons, theme, "Перезапустить", self._upd_restart, primary=True,
                 bg=T.CARD).pack(side="left")
        T.Button(ready_buttons, theme, "Позже", self._upd_later, outline=True,
                 bg=T.CARD).pack(side="left", padx=(p(6), 0))

        self._upd_buttons = tk.Frame(box, bg=T.CARD)
        self._upd_check_btn = T.Button(self._upd_buttons, theme, "Проверить обновления",
                                       self._upd_check, outline=True, bg=T.CARD)
        self._upd_install_btn = T.Button(self._upd_buttons, theme, "Обновить", self._upd_install,
                                         primary=True, bg=T.CARD)
        self._upd_dl_btn = T.Button(self._upd_buttons, theme, "Скачать установщик",
                                    self._upd_download_page, primary=True, bg=T.CARD)
        try:
            failure = update.last_failure()
        except Exception:  # noqa: BLE001 - служебный файл не должен мешать окну
            failure = ""
        if failure:
            self._upd_status.configure(text=f"Прошлое обновление поставилось не полностью: {failure}")
        self._upd_refresh()

    def _upd_refresh(self):
        """Расставляет кнопки и строки по текущему состоянию (только в Tk-потоке)."""
        info, busy = self._upd_info, self._upd_busy
        for widget in (self._upd_notes, self._upd_progress, self._upd_ready_row,
                       self._upd_buttons, self._upd_check_btn, self._upd_install_btn,
                       self._upd_dl_btn):
            widget.pack_forget()
        p = self.theme.p
        if str(self._upd_notes.cget("text")).strip():
            self._upd_notes.pack(fill="x", pady=(p(6), 0))
        if busy == "install":
            self._upd_progress.pack(fill="x")
        if self._upd_ready:
            self._upd_ready_row.pack(fill="x", pady=(p(8), 0))
        self._upd_buttons.pack(fill="x", pady=(p(8), 0))
        self._upd_check_btn.pack(side="left")
        idle = not busy
        if info.get("available") and info.get("needs_installer"):
            if info.get("installer_url"):
                self._upd_dl_btn.pack(side="left", padx=(p(6), 0))
        elif info.get("available") and info.get("can_install", True) and not self._upd_ready:
            self._upd_install_btn.pack(side="left", padx=(p(6), 0))
        self._upd_check_btn.set_enabled(idle)
        self._upd_install_btn.set_enabled(idle)
        self._upd_dl_btn.set_enabled(idle)

    def _upd_set_notes(self, text):
        self._upd_notes.configure(text=text)
        self._upd_refresh()

    def _upd_set_bar(self, done, total):
        bar = self._upd_bar
        bar.delete("all")
        w, h = self._upd_bar_w, self._upd_bar_h
        T.rounded_rect(bar, 0, 0, w, h, h / 2, fill=T.FIELD_BORDER)
        if total > 0 and done > 0:
            fill = max(h, int(w * min(1.0, done / total)))
            T.rounded_rect(bar, 0, 0, fill, h, h / 2, fill=T.PRIMARY)

    def on_update_event(self, event):
        """Событие демона (приходит из очереди моста, в Tk-потоке)."""
        if self._upd_card is None:
            return
        kind = event.get("type")
        if kind == "update":
            info = event.get("info") or {}
            self._upd_info = info
            if self._upd_busy == "check":
                self._upd_busy = ""
            if self._upd_busy != "install":
                self._upd_status.configure(text=update_status(info))
            self._upd_set_notes(update_notes(info) if info.get("available") else "")
        elif kind == "update-progress":
            self._upd_busy = "install"
            self._upd_set_bar(int(event.get("done") or 0), int(event.get("total") or 0))
            self._upd_caption.configure(text=progress_text(
                event.get("phase", "download"), int(event.get("done") or 0),
                int(event.get("total") or 0)))
            self._upd_refresh()
        elif kind == "update-ready":
            self._upd_busy = ""
            self._upd_ready = True
            self._upd_status.configure(text=f"Версия {event.get('version', '')} подготовлена")
            self._upd_refresh()
        elif kind == "update-error":
            # Ошибка — текст в статусе, кнопки снова доступны.
            self._upd_busy = ""
            self._upd_status.configure(text=str(event.get("message") or "Обновление не удалось"))
            self._upd_refresh()

    def _upd_run(self, target):
        """Запускает действие демона в потоке: Tk-поток не ждёт ни сети, ни диска."""
        import threading

        def work():
            try:
                target()
            except Exception as e:  # noqa: BLE001 - причину демон уже отправил событием
                LOG.debug("действие обновления завершилось ошибкой: %s", e)

        threading.Thread(target=work, name="update-ui", daemon=True).start()

    def _upd_check(self):
        if self._upd_busy or self.actions.check_updates is None:
            return
        self._upd_busy = "check"
        self._upd_status.configure(text="Проверяю…")
        self._upd_refresh()
        self._upd_run(self.actions.check_updates)

    def _upd_install(self):
        if self._upd_busy or self.actions.install_update is None:
            return
        self._upd_busy = "install"
        self._upd_status.configure(text="Скачиваю обновление…")
        self._upd_set_bar(0, 0)
        self._upd_caption.configure(text="Подключаюсь…")
        self._upd_refresh()
        self._upd_run(self.actions.install_update)

    def _upd_download_page(self):
        import webbrowser

        url = self._upd_info.get("installer_url") or self._upd_info.get("url")
        if url:
            webbrowser.open(url)

    def _upd_restart(self):
        restart = self.actions.restart_for_update
        if restart is None:
            return
        self._upd_ready = False
        self._upd_status.configure(text="Перезапускаю…")
        self._upd_refresh()
        # Запуск сценария — это Popen, но и он уходит в поток: окно не замирает.
        self._upd_run(restart)

    def _upd_later(self):
        self._upd_ready = False
        self._upd_status.configure(text="Обновление скачано, но не установлено. Перезапуск предложим снова, "
                                           "когда вы откроете настройки.")
        self._upd_refresh()

    def open_updates(self):
        """Из трея: показать раздел и сразу проверить."""
        if self._upd_card is None:
            return

        def reveal():
            try:
                total = max(1, self.body.winfo_reqheight())
                self.scroll.yview_moveto(max(0.0, min(1.0, self._upd_card.winfo_y() / total)))
            except tk.TclError:
                pass

        self.window.after_idle(reveal)
        self._upd_check()

    def _quit(self):
        self.close()
        self.actions.on_quit()

    def close(self):
        if self._mic_test is not None:
            try:
                self._mic_test.close()
            except tk.TclError:
                pass
            self._mic_test = None
        try:
            self._end_capture(False)
        finally:
            self.window.destroy()
            self.on_close()
