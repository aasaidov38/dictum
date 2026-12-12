"""Тема окна настроек: палитра, шрифты, ttk-стили и самодельные виджеты на Canvas."""

from __future__ import annotations

import math
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

from .dpi import scale_factor

# --- Палитра -----------------------------------------------------------------
PAGE = "#F1F2F6"
CARD = "#FFFFFF"
CARD_BORDER = "#E3E5EC"
TEXT = "#15171E"
MUTED = "#767C8C"
DISABLED_TEXT = "#B3B7C4"
ACCENT = "#5B57E0"
ACCENT_HOVER = "#6E6AEA"
SWITCH_OFF = "#D7DAE4"
SOFT = "#F4F5F9"
SEGMENT_BG = "#EFF1F6"
SEGMENT_SHADOW = "#DCDFE8"
PRIMARY = "#16181F"
PRIMARY_TEXT = "#FFFFFF"
PRIMARY_HOVER = "#2A2D38"
PRIMARY_PRESSED = "#0E1015"
GHOST_TEXT = "#3A3F4D"
GHOST_HOVER = "#E9EBF2"
GHOST_PRESSED = "#DDE0EA"
FIELD_BORDER = "#DCDEE8"
FIELD_BG = "#FFFFFF"

# Метрики в логических пикселях: вынесены сюда, чтобы окно и карточки считали одинаково.
PAGE_PAD = 10
CARD_PAD = 16
CARD_PAD_Y = 12
CARD_GAP = 6


def rounded_rect(canvas, x1, y1, x2, y2, r, **kw):
    """Скруглённый прямоугольник: polygon со smooth=True, угловые точки удвоены, чтобы дуги не «плыли»."""
    r = max(0.0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    pts = []
    # Дуги считаем честно (по 8 точек на угол): так smooth=True лишь сглаживает ступеньки.
    for cx, cy, start in ((x2 - r, y1 + r, -90), (x2 - r, y2 - r, 0),
                          (x1 + r, y2 - r, 90), (x1 + r, y1 + r, 180)):
        for i in range(9):
            angle = math.radians(start + 90 * i / 8)
            pts += [cx + r * math.cos(angle), cy + r * math.sin(angle)]
    kw.setdefault("outline", "")
    return canvas.create_polygon(pts, smooth=True, **kw)


def _pick(available, candidates, default):
    names = {name.lower(): name for name in available}
    for candidate in candidates:
        if candidate.lower() in names:
            return names[candidate.lower()]
    return default


class Theme:
    """Масштаб, шрифты и применение ttk-стилей для одного окна."""

    def __init__(self, root):
        self.root = root
        self.scale = scale_factor()
        families = tkfont.families(root)
        ui = _pick(families, ("Segoe UI Variable Text", "Segoe UI", "Tahoma"), "TkDefaultFont")
        mono = _pick(families, ("Cascadia Mono", "Consolas", "Courier New"), "TkFixedFont")
        self.family = ui
        self.body = tkfont.Font(root, family=ui, size=10)
        self.bold = tkfont.Font(root, family=ui, size=10, weight="bold")
        self.small = tkfont.Font(root, family=ui, size=9)
        self.small_bold = tkfont.Font(root, family=ui, size=9, weight="bold")
        self.title = tkfont.Font(root, family=ui, size=17, weight="bold")
        self.section = tkfont.Font(root, family=ui, size=11, weight="bold")
        self.mono = tkfont.Font(root, family=mono, size=11, weight="bold")

    def p(self, value):
        """Логические пиксели -> физические."""
        return round(value * self.scale)

    def apply_ttk(self):
        """Плоский стиль Combobox и popdown-списка (без 3D-рамок)."""
        style = ttk.Style(self.root)
        style.theme_use("clam")
        # Своя раскладка без элемента downarrow: он рисует рамку со стрелкой,
        # из-за которой поле выглядит как поле из Windows 95. Стрелку рисуем сами.
        style.layout("Dictum.TCombobox", [
            ("Combobox.field", {"sticky": "nswe", "children": [
                ("Combobox.padding", {"expand": "1", "sticky": "nswe", "children": [
                    ("Combobox.textarea", {"sticky": "nswe"}),
                ]}),
            ]}),
        ])
        style.configure(
            "Dictum.TCombobox", borderwidth=1, relief="flat", bordercolor=FIELD_BORDER,
            lightcolor=FIELD_BORDER, darkcolor=FIELD_BORDER, fieldbackground=FIELD_BG,
            background=FIELD_BG, foreground=TEXT,
            selectbackground=FIELD_BG, selectforeground=TEXT,
            padding=(self.p(10), self.p(7), self.p(36), self.p(7)),
        )
        style.map(
            "Dictum.TCombobox",
            fieldbackground=[("readonly", FIELD_BG), ("disabled", SOFT)],
            background=[("readonly", FIELD_BG), ("active", FIELD_BG)],
            foreground=[("readonly", TEXT)],
            selectbackground=[("readonly", FIELD_BG)],
            selectforeground=[("readonly", TEXT)],
            bordercolor=[("focus", ACCENT), ("hover", MUTED)],
            lightcolor=[("focus", ACCENT)], darkcolor=[("focus", ACCENT)],
        )
        # Полоса прокрутки без стрелок и рамок: тонкий желоб у правого края.
        style.layout("Dictum.Vertical.TScrollbar", [
            ("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
                ("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"}),
            ]}),
        ])
        style.configure(
            "Dictum.Vertical.TScrollbar", troughcolor=PAGE, background=SWITCH_OFF,
            bordercolor=PAGE, lightcolor=SWITCH_OFF, darkcolor=SWITCH_OFF,
            arrowsize=self.p(1), width=self.p(7),
        )
        style.map("Dictum.Vertical.TScrollbar",
                  background=[("pressed", MUTED), ("active", MUTED)])
        root = self.root
        root.option_add("*TCombobox*Listbox.background", FIELD_BG)
        root.option_add("*TCombobox*Listbox.foreground", TEXT)
        root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
        root.option_add("*TCombobox*Listbox.selectForeground", "#FFFFFF")
        root.option_add("*TCombobox*Listbox.borderWidth", 0)
        root.option_add("*TCombobox*Listbox.relief", "flat")
        root.option_add("*TCombobox*Listbox.font", self.body)

    def label(self, parent, text="", *, muted=False, font=None, bg=CARD, **kw):
        return tk.Label(parent, text=text, bg=bg, fg=MUTED if muted else TEXT,
                        font=font or (self.small if muted else self.body),
                        bd=0, highlightthickness=0, anchor="w", justify="left", **kw)


class Card(tk.Canvas):
    """Белая карточка со скруглением: внутренний Frame лежит в Canvas, высота подстраивается."""

    def __init__(self, parent, theme: Theme, width: int, title: str | None = None):
        p = theme.p
        self.theme, self.pad, self.pad_y = theme, p(CARD_PAD), p(CARD_PAD_Y)
        super().__init__(parent, width=width, height=p(40), bg=PAGE, bd=0, highlightthickness=0)
        self.card_width = width
        self.inner_width = width - 2 * self.pad
        self.body = tk.Frame(self, bg=CARD)
        self._win = self.create_window(self.pad, self.pad_y, window=self.body, anchor="nw",
                                       width=self.inner_width)
        if title:
            theme.label(self.body, title, font=theme.section).pack(fill="x", pady=(0, p(8)))
        self.body.bind("<Configure>", lambda e: self.sync())

    def sync(self):
        """Пересчитать высоту по содержимому и перерисовать фон."""
        height = self.body.winfo_reqheight() + 2 * self.pad_y
        if int(self.cget("height")) != height:
            self.configure(height=height)
        self.delete("bg")
        r = self.theme.p(14)
        rounded_rect(self, 1, 1, self.card_width - 1, height - 1, r,
                     fill=CARD, outline=CARD_BORDER, width=1, tags="bg")
        self.tag_lower("bg")


class Switch(tk.Canvas):
    """Тумблер 40×22 на BooleanVar; перерисовывается при любом изменении переменной."""

    def __init__(self, parent, theme: Theme, variable: tk.BooleanVar, bg=CARD):
        self.theme, self.var = theme, variable
        p = theme.p
        self.w, self.h = p(40), p(22)
        super().__init__(parent, width=self.w, height=self.h, bg=bg, bd=0,
                         highlightthickness=0, cursor="hand2")
        self.hover = False
        self.bind("<Button-1>", lambda e: self.toggle())
        self.bind("<Enter>", lambda e: self._hover(True))
        self.bind("<Leave>", lambda e: self._hover(False))
        self._trace = variable.trace_add("write", lambda *a: self.redraw())
        self.bind("<Destroy>", self._destroyed)
        self.redraw()

    def _destroyed(self, event):
        if event.widget is self:
            try:
                self.var.trace_remove("write", self._trace)
            except (tk.TclError, ValueError):
                pass

    def _hover(self, value):
        self.hover = value
        self.redraw()

    def toggle(self):
        self.var.set(not self.var.get())

    def redraw(self):
        try:
            self.delete("all")
        except tk.TclError:
            return
        w, h, p = self.w, self.h, self.theme.p
        on = bool(self.var.get())
        fill = (ACCENT_HOVER if self.hover else ACCENT) if on else SWITCH_OFF
        rounded_rect(self, 1, 1, w - 1, h - 1, h / 2, fill=fill)
        m = p(3)
        d = h - 2 * m
        x = w - m - d if on else m
        self.create_oval(x, m, x + d, m + d, fill="#FFFFFF", outline="#C9CCD8" if not on else fill,
                         width=1)


class Segmented(tk.Canvas):
    """Сегментированный контрол: серая «капсула» и белая пилюля под активным сегментом."""

    def __init__(self, parent, theme: Theme, variable: tk.StringVar, options, width: int, bg=CARD):
        self.theme, self.var, self.options = theme, variable, list(options)
        p = theme.p
        self.w, self.h, self.inset = width, p(38), p(3)
        super().__init__(parent, width=width, height=self.h, bg=bg, bd=0,
                         highlightthickness=0, cursor="hand2")
        # Ширина сегмента пропорциональна тексту (по жирному начертанию), остаток делится поровну.
        text = [theme.small_bold.measure(title) for _, title in self.options]
        free = self.w - 2 * self.inset - sum(text)
        pad = max(p(8), free / len(text))
        self.bounds, x = [], float(self.inset)
        for width_text in text:
            self.bounds.append((x, x + width_text + pad))
            x += width_text + pad
        self.bind("<Button-1>", self._click)
        self._trace = variable.trace_add("write", lambda *a: self.redraw())
        self.bind("<Destroy>", self._destroyed)
        self.redraw()

    def _destroyed(self, event):
        if event.widget is self:
            try:
                self.var.trace_remove("write", self._trace)
            except (tk.TclError, ValueError):
                pass

    def _click(self, event):
        for (left, right), (value, _) in zip(self.bounds, self.options):
            if left <= event.x < right:
                self.var.set(value)
                return

    def redraw(self):
        try:
            self.delete("all")
        except tk.TclError:
            return
        h, i = self.h, self.inset
        rounded_rect(self, 0, 0, self.w, h, h / 2, fill=SEGMENT_BG)
        current = self.var.get()
        for (left, right), (value, title) in zip(self.bounds, self.options):
            active = value == current
            if active:
                rounded_rect(self, left, i + 1, right, h - i + 1, (h - 2 * i) / 2, fill=SEGMENT_SHADOW)
                rounded_rect(self, left, i, right, h - i, (h - 2 * i) / 2, fill=CARD,
                             outline=CARD_BORDER, width=1)
            self.create_text((left + right) / 2, h / 2, text=title,
                             font=self.theme.small_bold if active else self.theme.small,
                             fill=TEXT if active else MUTED)


class Button(tk.Canvas):
    """Кнопка-пилюля с состояниями normal/hover/pressed/disabled. Виды: primary и ghost."""

    def __init__(self, parent, theme: Theme, text, command, *, primary=False, outline=False,
                 bg=PAGE):
        self.theme, self.text, self.command = theme, text, command
        self.primary, self.outline = primary, outline
        self.enabled, self.hover, self.pressed = True, False, False
        p = theme.p
        self.font = theme.bold if primary else theme.body
        self.w, self.h = self.font.measure(text) + p(40 if primary else 32), p(36)
        super().__init__(parent, width=self.w, height=self.h, bg=bg, bd=0,
                         highlightthickness=0, cursor="hand2")
        self.bind("<Enter>", lambda e: self._set(hover=True))
        self.bind("<Leave>", lambda e: self._set(hover=False))
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)
        self.redraw()

    def _set(self, **state):
        self.__dict__.update(state)
        self.redraw()

    def _press(self, event):
        if self.enabled:
            self._set(pressed=True)

    def _release(self, event):
        was, self.pressed = self.pressed, False
        self.redraw()
        if was and self.enabled and 0 <= event.x < self.w and 0 <= event.y < self.h:
            self.command()

    def set_enabled(self, enabled: bool):
        self.enabled = enabled
        if not enabled:
            self.hover = self.pressed = False
        self.configure(cursor="hand2" if enabled else "arrow")
        self.redraw()

    def redraw(self):
        try:
            self.delete("all")
        except tk.TclError:
            return
        w, h = self.w, self.h
        active = self.enabled
        if self.primary:
            fill = PRIMARY_PRESSED if (active and self.pressed) else \
                PRIMARY_HOVER if (active and self.hover) else PRIMARY
            if not active:
                fill = "#9CA0AC"
            rounded_rect(self, 1, 1, w - 1, h - 1, h / 2, fill=fill)
            color = PRIMARY_TEXT
        else:
            fill = GHOST_PRESSED if (active and self.pressed) else \
                GHOST_HOVER if (active and self.hover) else ""
            if fill or self.outline:
                rounded_rect(self, 1, 1, w - 1, h - 1, h / 2, fill=fill or CARD,
                             outline=FIELD_BORDER if self.outline else "", width=1)
            color = GHOST_TEXT if active else DISABLED_TEXT
        self.create_text(w / 2, h / 2, text=self.text, font=self.font, fill=color)


class Chip(tk.Canvas):
    """Скруглённый «чип» с названием клавиши (читает StringVar)."""

    def __init__(self, parent, theme: Theme, variable: tk.StringVar, width: int, bg=CARD):
        self.theme, self.var, self.w = theme, variable, width
        self.h = theme.p(40)
        super().__init__(parent, width=width, height=self.h, bg=bg, bd=0, highlightthickness=0)
        self._trace = variable.trace_add("write", lambda *a: self.redraw())
        self.bind("<Destroy>", self._destroyed)
        self.redraw()

    def _destroyed(self, event):
        if event.widget is self:
            try:
                self.var.trace_remove("write", self._trace)
            except (tk.TclError, ValueError):
                pass

    def redraw(self):
        try:
            self.delete("all")
        except tk.TclError:
            return
        rounded_rect(self, 1, 1, self.w - 1, self.h - 1, self.theme.p(12), fill=SOFT,
                     outline=CARD_BORDER, width=1)
        self.create_text(self.theme.p(16), self.h / 2, text=self.var.get(), anchor="w",
                         font=self.theme.mono, fill=TEXT)


class Chevron(tk.Canvas):
    """Маленькая стрелка «вниз» для полей выбора (штатная стрелка ttk слишком грубая)."""

    def __init__(self, parent, theme: Theme, command, bg=CARD):
        self.theme, self.command, self.hover = theme, command, False
        self.size = theme.p(18)
        super().__init__(parent, width=self.size, height=self.size, bg=bg, bd=0,
                         highlightthickness=0, cursor="hand2")
        self.bind("<Button-1>", lambda e: self.command())
        self.bind("<Enter>", lambda e: self._hover(True))
        self.bind("<Leave>", lambda e: self._hover(False))
        self.redraw()

    def _hover(self, value):
        self.hover = value
        self.redraw()

    def redraw(self):
        try:
            self.delete("all")
        except tk.TclError:
            return
        p, s = self.theme.p, self.size
        c, half, arm = s / 2, p(4), p(4)
        self.create_line(c - half, c - arm / 2, c, c + arm / 2, c + half, c - arm / 2,
                         fill=TEXT if self.hover else MUTED, width=max(1, p(1.6)),
                         capstyle="round", joinstyle="round")


class Select(tk.Frame):
    """Поле выбора: плоский ttk.Combobox и наша стрелка поверх правого края.

    Клик по стрелке пропускаем в Combobox синтетическим событием: у readonly-поля
    клик в любом месте раскрывает список, поэтому поведение остаётся штатным.
    Наружу отдаём current() и ["values"], как у Combobox.
    """

    def __init__(self, parent, theme: Theme, values, selected=0, bg=CARD):
        p = theme.p
        super().__init__(parent, bg=bg)
        self.theme = theme
        self.combo = ttk.Combobox(self, state="readonly", values=list(values),
                                  font=theme.body, takefocus=False,
                                  style="Dictum.TCombobox")
        self.combo.pack(fill="both", expand=True)
        self.arrow = Chevron(self, theme, self._open, bg=bg)
        self.arrow.place(relx=1.0, rely=0.5, anchor="e", x=-p(10))
        # Выбор не должен оставлять синее выделение текста.
        self.combo.bind("<<ComboboxSelected>>", lambda e: self.combo.selection_clear())
        self.combo.current(selected)

    def _open(self):
        try:
            self.combo.event_generate("<Button-1>", x=2, y=self.combo.winfo_height() // 2)
        except tk.TclError:
            pass

    def current(self, index=None):
        return self.combo.current() if index is None else self.combo.current(index)

    def get(self):
        return self.combo.get()

    def set(self, value):
        return self.combo.set(value)

    def __getitem__(self, key):
        return self.combo[key]

    def __setitem__(self, key, value):
        self.combo[key] = value


class Hint(tk.Label):
    """Серая подсказка: место в раскладке занимает только когда текст есть."""

    def __init__(self, parent, theme: Theme, bg=CARD, **kw):
        self._theme, self._shown = theme, False
        super().__init__(parent, bg=bg, fg=MUTED, font=theme.small, bd=0,
                         highlightthickness=0, anchor="w", justify="left", text="", **kw)

    def configure(self, **kw):
        text = kw.get("text")
        result = super().configure(**kw)
        if text is not None:
            self._show(bool(str(text).strip()))
        return result

    config = configure

    def _show(self, visible: bool):
        if visible == self._shown:
            return
        self._shown = visible
        if visible:
            self.pack(fill="x", pady=(self._theme.p(4), 0))
        else:
            self.pack_forget()


def make_logo(parent, theme: Theme, bg=PAGE):
    """Марка: четыре скруглённых столбика-«эквалайзера» в акцентном цвете."""
    p = theme.p
    size = p(40)
    canvas = tk.Canvas(parent, width=size, height=size, bg=bg, bd=0, highlightthickness=0)
    bar, gap = p(6), p(4)
    heights = (14, 28, 20, 24)
    total = 4 * bar + 3 * gap
    x = (size - total) / 2
    for height in heights:
        hh = p(height)
        rounded_rect(canvas, x, (size - hh) / 2, x + bar, (size + hh) / 2, bar / 2, fill=ACCENT)
        x += bar + gap
    return canvas


def app_icon(size: int = 64):
    """Значок окна: тот же мотив, что у значка в трее — тёмный круг и полосы уровня."""
    try:
        from PIL import Image, ImageDraw, ImageTk
    except ImportError:  # без Pillow окно просто останется со значком по умолчанию
        return None
    scale = 4
    canvas = size * scale
    image = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse((0, 0, canvas - 1, canvas - 1), fill="#101114")
    u = canvas / 32.0
    bars, width, gap = (8.0, 17.0, 10.0), 3.0, 3.0
    left = (32.0 - (len(bars) * width + (len(bars) - 1) * gap)) / 2
    for index, height in enumerate(bars):
        x = left + index * (width + gap)
        top = 16.0 - height / 2
        draw.rounded_rectangle((x * u, top * u, (x + width) * u, (top + height) * u),
                               radius=1.2 * u, fill="#FFFFFF")
    image = image.resize((size, size), Image.Resampling.LANCZOS)
    try:
        return ImageTk.PhotoImage(image)
    except Exception:  # noqa: BLE001 - значок не стоит падения окна
        return None


def work_area():
    """Рабочая область экрана без панели задач: (left, top, right, bottom) в физических px."""
    try:
        import ctypes
        from ctypes import wintypes

        rect = wintypes.RECT()
        spi = ctypes.windll.user32.SystemParametersInfoW
        spi.argtypes = (wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT)
        if spi(0x0030, 0, ctypes.byref(rect), 0):  # SPI_GETWORKAREA
            return rect.left, rect.top, rect.right, rect.bottom
    except Exception:
        pass
    return None


def frame_extents(window):
    """Рамка и заголовок окна: (ширина, высота) в физических px.

    Геометрия Tk задаёт клиентскую область, поэтому на экране окно выше и
    шире заданного. Пока окно не показано, точных размеров нет — считаем по
    системным метрикам: заголовок и двойная рамка.
    """
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        if window.winfo_viewable():
            hwnd = user32.GetParent(window.winfo_id()) or window.winfo_id()
            outer, client = wintypes.RECT(), wintypes.RECT()
            if user32.GetWindowRect(hwnd, ctypes.byref(outer)) and \
                    user32.GetClientRect(hwnd, ctypes.byref(client)):
                w = (outer.right - outer.left) - (client.right - client.left)
                h = (outer.bottom - outer.top) - (client.bottom - client.top)
                if 0 <= w < 200 and 0 <= h < 200:
                    return w, h
        caption = user32.GetSystemMetrics(4)  # SM_CYCAPTION
        frame = user32.GetSystemMetrics(32) or 8  # SM_CXSIZEFRAME
        return 2 * frame, caption + 2 * frame
    except Exception:
        return 0, 0


def round_window_corners(window):
    """Best-effort: скруглить углы окна на Windows 11 (ошибки глушим)."""
    try:
        import ctypes

        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id()) or window.winfo_id()
        value = ctypes.c_int(2)  # DWMWCP_ROUND
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd), 33, ctypes.byref(value), ctypes.sizeof(value))
    except Exception:
        pass
