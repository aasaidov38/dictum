"""Значок и меню области уведомлений Windows."""

import ctypes
import logging
import time
from ctypes import wintypes
from threading import Lock

import pystray
from PIL import Image, ImageDraw
from pystray._util import win32

LOG = logging.getLogger(__name__)

# Свой вызов Shell_NotifyIcon: pystray бросает результат на пол.
_shell32 = ctypes.WinDLL("shell32", use_last_error=True)
_shell32.Shell_NotifyIconW.argtypes = (wintypes.DWORD, ctypes.POINTER(win32.NOTIFYICONDATAW))
_shell32.Shell_NotifyIconW.restype = wintypes.BOOL

# Три полосы уровня: при 16 пикселях микрофон сливался в белое пятно,
# а полосы остаются различимыми даже в узком лотке.
_BARS = (8.0, 17.0, 10.0)


def _tolerate_message_filter_errors():
    """pystray падает целиком, если ChangeWindowMessageFilterEx вернул «доступ запрещён».

    Вызов нужен лишь повышенным процессам (чтобы получать TaskbarCreated), значку он
    не обязателен — ошибку глотаем, иначе иконка не создаётся и поток трея зависает.
    """
    try:
        from pystray._util import win32 as util
    except ImportError:
        return
    original = getattr(util, "ChangeWindowMessageFilterEx", None)
    if original is None or getattr(original, "_dictum_tolerant", False):
        return

    def tolerant(*args):
        try:
            return original(*args)
        except OSError:
            return 0

    tolerant._dictum_tolerant = True
    util.ChangeWindowMessageFilterEx = tolerant


def _tray_size() -> int:
    """Размер значка в лотке: 16 при 100 %, 20 при 125 %, 24 при 150 %."""
    try:
        size = int(ctypes.windll.user32.GetSystemMetrics(49))  # SM_CXSMICON
    except Exception:  # noqa: BLE001 - не Windows или урезанный user32
        size = 16
    return min(max(size, 16), 64)


def _icon(recording: bool) -> Image.Image:
    """Рисует значок сразу в нужном размере: виндовое масштабирование мылит."""
    size = _tray_size()
    scale = 4
    canvas = size * scale
    image = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse((0, 0, canvas - 1, canvas - 1), fill="#101114")
    accent = "#ff5257" if recording else "#ffffff"
    if recording:
        draw.ellipse((0, 0, canvas - 1, canvas - 1), outline=accent, width=scale)
    u = canvas / 32.0  # система координат 32×32, как у обычного значка
    width, gap = 3.0, 3.0
    total = len(_BARS) * width + (len(_BARS) - 1) * gap
    left = (32.0 - total) / 2
    for index, height in enumerate(_BARS):
        x = left + index * (width + gap)
        top = 16.0 - height / 2
        draw.rounded_rectangle((x * u, top * u, (x + width) * u, (top + height) * u),
                               radius=1.2 * u, fill=accent)
    return image.resize((size, size), Image.Resampling.LANCZOS)


def _error_text(code: int | None) -> str:
    if not code:
        return "без кода"
    try:
        return f"код {code}: {ctypes.WinError(code).strerror}"
    except Exception:  # noqa: BLE001 - текст ошибки не должен ломать запуск
        return f"код {code}"


class _CheckedIcon(pystray.Icon):
    """pystray.Icon, который помнит, приняла ли оболочка значок.

    pystray не смотрит на результат Shell_NotifyIcon. Если оболочка отказала
    (например, процесс запущен с мандатной меткой Low — папка помечена
    песочницей, — и не имеет права писать в панель задач), значок молча
    не появляется, и приложение выглядит незапущенным.
    """

    def __init__(self, *args, **kwargs):
        self.added: bool | None = None
        self.add_error: int | None = None
        super().__init__(*args, **kwargs)

    def _message(self, code, flags, **kwargs):
        data = win32.NOTIFYICONDATAW(
            cbSize=ctypes.sizeof(win32.NOTIFYICONDATAW),
            hWnd=self._hwnd,
            hID=id(self),
            uFlags=flags,
            **kwargs,
        )
        ctypes.set_last_error(0)
        ok = bool(_shell32.Shell_NotifyIconW(code, ctypes.byref(data)))
        if code == win32.NIM_ADD:
            self.added = ok
            self.add_error = None if ok else ctypes.get_last_error()
        return ok


class Tray:
    def __init__(self, post, can_test_mic, recording, can_update=False, can_history=False,
                 can_models=False):
        _tolerate_message_filter_errors()
        self._lock = Lock()
        self._ready = self._closed = False
        self._post = post
        self._recording = recording
        self._images = {False: _icon(False), True: _icon(True)}

        def enqueue(command):
            return lambda: post({"type": "_tray", "value": command})

        item = pystray.MenuItem
        menu = pystray.Menu(
            item("Настройки…", enqueue("settings"), default=True),
            item("История…", enqueue("history"), enabled=can_history),
            item("Скачать модели…", enqueue("models"), enabled=can_models),
            item("Проверить микрофон", enqueue("test_mic"), enabled=can_test_mic),
            item("Проверить обновления", enqueue("updates"), enabled=can_update),
            item("Открыть журнал", enqueue("log")),
            pystray.Menu.SEPARATOR,
            item("Выход", enqueue("quit")),
        )
        self._icon = _CheckedIcon("dictum", self._images[recording], "Dictum", menu)
        self._icon.run_detached(setup=self._setup)

    def _setup(self, icon):
        # При немедленном выходе HWND трея может быть ещё не создан.
        with self._lock:
            self._ready = True
            if self._closed:
                icon.stop()
                return
            icon.icon = self._images[self._recording]
            icon.visible = True
        self._confirm(icon)

    def _confirm(self, icon) -> None:
        """Проверяет, что оболочка взяла значок, и повторяет попытку."""
        for attempt in range(3):
            if icon.added:
                LOG.info("значок в трее добавлен")
                return
            if self._closed:
                return
            time.sleep(0.5)
            if self._closed:
                return
            try:
                icon._show()  # noqa: SLF001 - повторный NIM_ADD тем же окном
            except Exception as e:  # noqa: BLE001 - причину уже сообщим ниже
                LOG.debug("повтор значка не удался: %s", e)
                break
        LOG.warning(
            "значок в трее не добавлен (%s) — окно настроек откроется вместо него; "
            "обычно причина в папке с мандатной меткой Low (песочница) или в запрете "
            "политики на значки", _error_text(icon.add_error))
        try:
            self._post({"type": "tray_failed", "code": icon.add_error})
        except Exception as e:  # noqa: BLE001 - UI не должен ронять трей
            LOG.debug("не удалось сообщить об отказе трея: %s", e)

    def diagnostics(self) -> dict:
        icon = self._icon
        return {
            "ready": self._ready,
            "added": getattr(icon, "added", None),
            "error": getattr(icon, "add_error", None),
            "visible": bool(getattr(icon, "visible", False)),
            "hwnd": getattr(icon, "_hwnd", None),
        }

    def set_recording(self, recording):
        with self._lock:
            if recording != self._recording:
                self._recording = recording
                if self._ready and not self._closed:
                    self._icon.icon = self._images[recording]

    def close(self):
        with self._lock:
            self._closed = True
            ready = self._ready
        if ready:
            self._icon.stop()
