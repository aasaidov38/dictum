"""Вставка готового текста в активное окно.

Два способа, оба через WinAPI без внешних зависимостей:
  * paste — текст в буфер обмена и Ctrl+V (мгновенно, но перебивает буфер);
  * type  — посимвольный ввод через KEYEVENTF_UNICODE (медленнее, зато
            работает там, где вставка запрещена: поля паролей, RDP, игры).
По умолчанию — paste с восстановлением прежнего содержимого буфера.

Буфер обмена мы трогаем только если там обычный текст или пусто: картинки,
файлы и диапазоны Excel EmptyClipboard стёр бы безвозвратно, поэтому в таком
случае вставка идёт посимвольно, а буфер остаётся нетронутым.
"""
from __future__ import annotations

import contextlib
import ctypes
import threading
import time
from ctypes import wintypes
from pathlib import Path

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

CF_TEXT = 1
CF_OEMTEXT = 7
CF_UNICODETEXT = 13
CF_LOCALE = 16
GMEM_MOVEABLE = 0x0002
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_BACK = 0x08
VK_V = 0x56
SW_RESTORE = 9
SMTO_ABORTIFHUNG = 0x0002

# Прототипы обязательны: без них ctypes считает HANDLE 32-битным int и
# обрезает адрес — обращение к памяти падает с нарушением доступа.
user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.OpenClipboard.restype = wintypes.BOOL
user32.CloseClipboard.restype = wintypes.BOOL
user32.EmptyClipboard.restype = wintypes.BOOL
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.GetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.SetClipboardData.restype = wintypes.HANDLE
user32.EnumClipboardFormats.argtypes = [wintypes.UINT]
user32.EnumClipboardFormats.restype = wintypes.UINT
user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
user32.RegisterClipboardFormatW.restype = wintypes.UINT
user32.GetClipboardSequenceNumber.argtypes = []
user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.SendInput.argtypes = [wintypes.UINT, ctypes.c_void_p, ctypes.c_int]
user32.SendInput.restype = wintypes.UINT
user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
user32.MapVirtualKeyW.restype = wintypes.UINT
user32.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.c_void_p]
user32.GetGUIThreadInfo.restype = wintypes.BOOL
user32.SendMessageTimeoutW.argtypes = [
    wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
    wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t),
]
user32.SendMessageTimeoutW.restype = wintypes.LPARAM
kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wintypes.HANDLE
kernel32.GlobalLock.argtypes = [wintypes.HANDLE]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [wintypes.HANDLE]
kernel32.GlobalUnlock.restype = wintypes.BOOL
kernel32.GlobalFree.argtypes = [wintypes.HANDLE]
kernel32.GlobalFree.restype = wintypes.HANDLE
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD

WM_PASTE = 0x0302
WM_PASTE_TIMEOUT_MS = 500  # зависшее окно не должно держать рабочий поток

# Итоги попытки вставки через буфер.
_OK = "ok"
_FAIL = "fail"
_SKIP = "skip"  # буфер не наш (картинка, файлы, занят) — не трогали, идём посимвольно

RESTORE_DELAY_S = 0.35  # приложение-получатель должно успеть забрать текст


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", _INPUTUNION)]


# --- флаг «идёт вставка» --------------------------------------------------
#
# Вставка сама шлёт Ctrl и Shift. Если горячая клавиша — ctrl или shift,
# поллер примет это за нажатие и запустит новую запись. Демон проверяет
# is_inserting() и игнорирует клавиши, пока вставка не закончилась.

_INSERT_TAIL_S = 0.15  # события клавиш доходят до слушателя с небольшой задержкой
_flag_lock = threading.Lock()
_insert_depth = 0
_insert_until = 0.0


def is_inserting() -> bool:
    """True, пока идёт вставка и ещё короткое время после неё."""
    with _flag_lock:
        return _insert_depth > 0 or time.monotonic() < _insert_until


@contextlib.contextmanager
def inserting():
    """Контекст «идёт вставка»: поднимает флаг и держит его чуть дольше выхода."""
    global _insert_depth, _insert_until
    with _flag_lock:
        _insert_depth += 1
    try:
        yield
    finally:
        with _flag_lock:
            _insert_depth -= 1
            _insert_until = time.monotonic() + _INSERT_TAIL_S


# --- низкоуровневый ввод --------------------------------------------------

def _send(*inputs: _INPUT) -> int:
    arr = (_INPUT * len(inputs))(*inputs)
    return user32.SendInput(len(inputs), arr, ctypes.sizeof(_INPUT))


def _send_all(*inputs: _INPUT) -> bool:
    """Отправляет события и сообщает, прошли ли все.

    SendInput возвращает 0, если окно с повышенными правами (UIPI) или
    блокировка ввода отбросили события, — молча это терять нельзя.
    """
    return _send(*inputs) == len(inputs)


def _key(vk: int, up: bool = False) -> _INPUT:
    """Нажатие виртуальной клавиши.

    Скан-код обязателен: без него часть приложений (в том числе WinForms)
    не распознаёт Ctrl+V и вставка молча не срабатывает.
    """
    item = _INPUT()
    item.type = INPUT_KEYBOARD
    item.union.ki = _KEYBDINPUT(
        wVk=vk,
        wScan=user32.MapVirtualKeyW(vk, 0),
        dwFlags=KEYEVENTF_KEYUP if up else 0,
        time=0,
        dwExtraInfo=None,
    )
    return item


def _utf16_units(ch: str) -> list[int]:
    """Кодовые единицы UTF-16: для символов вне BMP (эмодзи) это суррогатная пара.

    wScan — 16 бит, ord() для U+1F600 в нём обрезается и вводится мусор.
    """
    raw = ch.encode("utf-16-le", errors="surrogatepass")
    return [int.from_bytes(raw[i:i + 2], "little") for i in range(0, len(raw), 2)]


def _char_inputs(ch: str) -> tuple[_INPUT, ...]:
    items = []
    for unit in _utf16_units(ch):
        item = _INPUT()
        item.type = INPUT_KEYBOARD
        item.union.ki = _KEYBDINPUT(
            wVk=0, wScan=unit, dwFlags=KEYEVENTF_UNICODE, time=0, dwExtraInfo=None
        )
        items.append(item)
    return tuple(items)


def _key_down(vk: int) -> bool:
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


def _wait_modifiers_released(timeout: float = 0.2) -> bool:
    """Ждёт отпускания Ctrl/Alt/Shift.

    Прогревочный Shift при зажатом Alt даёт Alt+Shift и переключает раскладку,
    а лишний Ctrl превращает вставку в чужое сочетание. Ждём недолго: если
    клавишу держат намеренно, всё равно продолжаем.
    """
    deadline = time.monotonic() + timeout
    while any(_key_down(vk) for vk in (VK_CONTROL, VK_MENU, VK_SHIFT)):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.01)
    return True


# --- буфер обмена ---------------------------------------------------------

_clip_lock = threading.RLock()


class _Chain:
    """Что вернуть в буфер: оригинал пользователя и «отпечаток» нашей установки."""

    __slots__ = ("original", "seq", "gen")

    def __init__(self, original: str | None, seq: int, gen: int) -> None:
        self.original = original  # None — буфер был пуст
        self.seq = seq            # GetClipboardSequenceNumber сразу после нашей записи
        self.gen = gen            # поколение: восстанавливает только последняя вставка


_chain: _Chain | None = None
_generation = 0
_format_ids: dict[str, int] = {}


def _clipboard_seq() -> int:
    return int(user32.GetClipboardSequenceNumber())


def _format_id(name: str) -> int:
    if name not in _format_ids:
        _format_ids[name] = int(user32.RegisterClipboardFormatW(name))
    return _format_ids[name]


# Форматы приватности: без них менеджеры буфера и история Win+V сохраняют диктовку.
_PRIVACY_FORMATS = (
    "ExcludeClipboardContentFromMonitorProcessing",
    "CanIncludeInClipboardHistory",
    "CanUploadToCloudClipboard",
)


def _clipboard_formats() -> set[int]:
    """Форматы в буфере; вызывать при открытом буфере."""
    formats: set[int] = set()
    fmt = user32.EnumClipboardFormats(0)
    while fmt:
        formats.add(int(fmt))
        fmt = user32.EnumClipboardFormats(fmt)
    return formats


def _read_clipboard() -> tuple[str, str | None]:
    """Читает буфер с ретраями. Возвращает (статус, текст).

    Статусы: ok — только текст; rich — текст плюс другие форматы (восстановить
    их мы не сможем); empty; nontext — текста нет; busy — буфер не открылся.
    """
    for _ in range(8):
        if user32.OpenClipboard(None):
            try:
                formats = _clipboard_formats()
                if not formats:
                    return "empty", None
                if CF_UNICODETEXT not in formats:
                    return "nontext", None
                handle = user32.GetClipboardData(CF_UNICODETEXT)
                ptr = kernel32.GlobalLock(handle) if handle else None
                if not ptr:
                    return "busy", None
                try:
                    text = ctypes.wstring_at(ptr)
                finally:
                    kernel32.GlobalUnlock(handle)
                plain = {CF_TEXT, CF_OEMTEXT, CF_UNICODETEXT, CF_LOCALE}
                plain |= {_format_id(name) for name in _PRIVACY_FORMATS}
                return ("ok" if formats <= plain else "rich"), text
            finally:
                user32.CloseClipboard()
        time.sleep(0.04)
    return "busy", None


def get_clipboard_text() -> str | None:
    """Текст из буфера (с ретраями) или None, если текста нет либо буфер занят."""
    status, text = _read_clipboard()
    return text if status in ("ok", "rich") else None


def _put_dword_format(name: str, value: int) -> None:
    """Кладёт DWORD в служебный формат; ошибки не важны — это лишь приватность."""
    handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, 4)
    if not handle:
        return
    ptr = kernel32.GlobalLock(handle)
    if not ptr:
        kernel32.GlobalFree(handle)
        return
    ctypes.c_uint32.from_address(ptr).value = value
    kernel32.GlobalUnlock(handle)
    if not user32.SetClipboardData(_format_id(name), handle):
        kernel32.GlobalFree(handle)  # при неудаче память остаётся за нами


def _write_clipboard(text: str, private: bool) -> bool:
    """Одна запись текста в буфер с ретраями открытия; без учёта цепочки."""
    data = (text + "\0").encode("utf-16-le")
    for _ in range(8):
        if user32.OpenClipboard(None):
            try:
                user32.EmptyClipboard()
                handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
                if not handle:
                    return False
                ptr = kernel32.GlobalLock(handle)
                if not ptr:
                    kernel32.GlobalFree(handle)
                    return False
                ctypes.memmove(ptr, data, len(data))
                kernel32.GlobalUnlock(handle)
                if not user32.SetClipboardData(CF_UNICODETEXT, handle):
                    kernel32.GlobalFree(handle)
                    return False
                if private:
                    _put_dword_format("ExcludeClipboardContentFromMonitorProcessing", 0)
                    _put_dword_format("CanIncludeInClipboardHistory", 0)
                    _put_dword_format("CanUploadToCloudClipboard", 0)
                return True
            finally:
                user32.CloseClipboard()
        time.sleep(0.04)
    return False


def _clear_clipboard() -> bool:
    for _ in range(8):
        if user32.OpenClipboard(None):
            try:
                return bool(user32.EmptyClipboard())
            finally:
                user32.CloseClipboard()
        time.sleep(0.04)
    return False


def set_clipboard_text(text: str, *, private: bool = False) -> bool:
    """Кладёт текст в буфер, повторяя попытку: буфер часто занят другим процессом.

    private=True добавляет форматы, запрещающие историю Win+V, облачную
    синхронизацию и обработку менеджерами буфера.
    """
    with _clip_lock:
        return _write_clipboard(text, private)


def _prepare_clipboard(text: str, restore: bool) -> str:
    """Кладёт диктовку в буфер и запоминает, что вернуть потом.

    Под блокировкой, чтобы вторая диктовка подряд не приняла текст первой за
    «прежнее содержимое». Если буфер всё ещё содержит нашу предыдущую запись
    (номер последовательности не менялся), оригинал берём из цепочки — от
    самого первого, а не из буфера.
    """
    global _chain, _generation
    with _clip_lock:
        original: str | None = None
        if restore:
            chain = _chain
            if chain is not None and _clipboard_seq() == chain.seq:
                original = chain.original
            else:
                status, current = _read_clipboard()
                if status not in ("ok", "empty"):
                    # Картинка, файлы, Excel или занятый буфер: не рискуем.
                    _chain = None
                    return _SKIP
                original = current
        if not _write_clipboard(text, private=True):
            _chain = None
            return _FAIL
        if restore:
            _generation += 1
            _chain = _Chain(original, _clipboard_seq(), _generation)
        else:
            _chain = None
        return _OK


def _schedule_restore() -> None:
    """Запускает отложенное восстановление буфера для текущей цепочки."""
    with _clip_lock:
        chain = _chain
    if chain is None:
        return
    threading.Thread(target=_restore_worker, args=(chain.gen,), daemon=True).start()


def _restore_worker(gen: int) -> None:
    global _chain
    time.sleep(RESTORE_DELAY_S)
    with _clip_lock:
        chain = _chain
        if chain is None or chain.gen != gen:
            return  # новая вставка продолжила цепочку и восстановит сама
        _chain = None
        if _clipboard_seq() != chain.seq:
            return  # пользователь успел скопировать своё — его буфер не трогаем
        if chain.original is None:
            _clear_clipboard()
        else:
            _write_clipboard(chain.original, private=False)


def _forget_chain() -> None:
    """Отказ от восстановления: диктовка остаётся в буфере для ручной вставки."""
    global _chain
    with _clip_lock:
        _chain = None


# --- активное окно --------------------------------------------------------

def foreground_window() -> tuple[int, str]:
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return 0, ""
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buf, 512)
    return int(hwnd), buf.value


def process_name(hwnd: int) -> str:
    """Имя процесса окна без пути, в нижнем регистре (например, code.exe).

    Для окна процесса с повышенными правами OpenProcess не сработает —
    вернём пустую строку, и профиль определится по заголовку.
    """
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    try:
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
        if not pid.value:
            return ""
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not handle:
            return ""
        try:
            size = wintypes.DWORD(1024)
            buf = ctypes.create_unicode_buffer(size.value)
            if not kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return ""
            return Path(buf.value).name.lower()
        finally:
            kernel32.CloseHandle(handle)
    except Exception:  # noqa: BLE001 - профиль приложения не должен ломать вставку
        return ""


def send_backspaces(count: int) -> bool:
    """Стирает count символов Backspace'ом в активном окне."""
    count = int(count)
    if count <= 0:
        return False
    count = min(count, 400)
    inputs: list[_INPUT] = []
    for _ in range(count):
        inputs.append(_key(VK_BACK))
        inputs.append(_key(VK_BACK, up=True))
    with inserting():
        return _send_all(*inputs)


def insert_text(text: str, *, mode: str = "auto", paste_delay_ms: int = 150,
                restore_clipboard: bool = True, trailing_space: bool = False,
                keep_newlines: bool = False) -> bool:
    """Вставляет текст в текущий фокус. Возвращает False, если ничего не отправилось.

    trailing_space дописывает один пробел после фразы: диктовку обычно
    продолжают, и без пробела слова склеиваются с продолжением ("Приветмир").
    Пробел идёт в том же проходе вставки, а не отдельным нажатием: иначе между
    фразой и пробелом проскакивает задержка, и в приложениях с автодополнением
    или автозаменой пробел приходит уже к изменённому тексту.

    Режимы:
      auto    — Ctrl+V, а если не вышло, посимвольный ввод;
      paste   — только Ctrl+V;
      message — WM_PASTE в контрол с фокусом: самый надёжный путь для полей
                ввода, но не работает в терминалах и в web-полях;
      type    — посимвольный ввод, медленно и без буфера обмена.

    Если буфер обмена содержит не текст (картинка, файлы), любой из буферных
    режимов уходит на посимвольный ввод и буфер не трогает. При неудаче
    вставки через буфер (False) текст остаётся в буфере обмена.
    """
    text = (text or "").replace("\r\n", "\n")
    if keep_newlines:
        # Команды форматирования вставляют \n: срезаем только пробелы и табы.
        text = text.strip(" \t\r")
    else:
        text = text.strip()
    if not text:
        return False
    if trailing_space:
        text += " "
    with inserting():
        return _insert(text, mode, paste_delay_ms, restore_clipboard)


def _insert(text: str, mode: str, paste_delay_ms: int, restore_clipboard: bool) -> bool:
    outcome = _SKIP
    if mode == "message":
        outcome = _paste_message(text, restore_clipboard)
        if outcome == _OK:
            return True
        if outcome == _FAIL:
            _forget_chain()
            return False
    elif mode in ("auto", "paste"):
        outcome = _paste(text, paste_delay_ms, restore_clipboard)
        if outcome == _OK:
            return True
        if outcome == _FAIL and mode == "paste":
            _forget_chain()
            return False
    # auto после неудачи, а также любой режим при чужом содержимом буфера
    typed = _type(text)
    if outcome == _FAIL:
        # Текст лежит в буфере: после успешного ввода возвращаем оригинал,
        # после провала оставляем диктовку, чтобы её можно было вставить руками.
        if typed:
            _schedule_restore()
        else:
            _forget_chain()
    return typed


class _GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND),
        ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND),
        ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND),
        ("hwndCaret", wintypes.HWND),
        ("rcCaret", wintypes.RECT),
    ]


def focused_control() -> int:
    """Контрол с клавиатурным фокусом в активном окне (может быть в другом процессе)."""
    info = _GUITHREADINFO()
    info.cbSize = ctypes.sizeof(_GUITHREADINFO)
    if not user32.GetGUIThreadInfo(0, ctypes.byref(info)):
        return 0
    return int(info.hwndFocus or 0)


def _send_wm_paste(hwnd: int) -> bool:
    """WM_PASTE с таймаутом: SendMessageW навсегда блокируется на зависшем окне."""
    result = ctypes.c_size_t(0)
    ok = user32.SendMessageTimeoutW(
        hwnd, WM_PASTE, 0, 0, SMTO_ABORTIFHUNG, WM_PASTE_TIMEOUT_MS, ctypes.byref(result)
    )
    return bool(ok)


def _paste_message(text: str, restore_clipboard: bool) -> str:
    hwnd = focused_control()
    if not hwnd:
        return _FAIL
    outcome = _prepare_clipboard(text, restore_clipboard)
    if outcome != _OK:
        return outcome
    time.sleep(0.05)
    if not _send_wm_paste(hwnd):
        # Окно могло просто задержаться и вставит позже: буфер не восстанавливаем,
        # иначе оно вставит уже старое содержимое.
        return _FAIL
    time.sleep(0.05)
    _schedule_restore()
    return _OK


def _warmup() -> bool:
    """Пустое нажатие Shift перед вставкой.

    Первое синтетическое нажатие после смены фокуса некоторые приложения
    (WinForms, часть редакторов) проглатывают: окно ещё дорабатывает активацию.
    Дешевле отдать ему безвредный Shift, чем потерять первый символ.
    Возвращает False, если ввод заблокирован.
    """
    return _send_all(_key(0xA0)) and _send_all(_key(0xA0, up=True))


def _press_ctrl_v() -> bool:
    # События идут отдельными вызовами с паузами: если отправить все четыре
    # разом, часть приложений не успевает увидеть зажатый Ctrl и вставка молчит.
    if not _send_all(_key(VK_CONTROL)):
        return False
    time.sleep(0.03)
    v_down = _send_all(_key(VK_V))
    ok = False
    if v_down:
        time.sleep(0.03)
        ok = _send_all(_key(VK_V, up=True))
        time.sleep(0.02)
    if v_down and not ok:
        _send_all(_key(VK_V, up=True))
    # Ctrl отпускаем в любом случае, иначе он залипнет в системе.
    _send_all(_key(VK_CONTROL, up=True))
    return ok


def _paste(text: str, paste_delay_ms: int, restore_clipboard: bool) -> str:
    outcome = _prepare_clipboard(text, restore_clipboard)
    if outcome != _OK:
        return outcome
    time.sleep(0.10)  # буфер обмена обновляется с задержкой: раньше Ctrl+V читает старое
    _wait_modifiers_released()
    if not _warmup():
        return _FAIL
    time.sleep(0.02)
    if not _press_ctrl_v():
        return _FAIL
    time.sleep(max(0, paste_delay_ms) / 1000)
    _schedule_restore()
    return _OK


def _type(text: str) -> bool:
    """Посимвольный ввод: единственный способ, когда вставка запрещена."""
    _wait_modifiers_released()
    if not _warmup():
        return False
    time.sleep(0.03)
    for ch in text:
        if ch == "\n":
            if not _send_all(_key(0x0D), _key(0x0D, up=True)):
                return False
            time.sleep(0.004)
            continue
        # Суррогатная пара уходит одним вызовом, чтобы её не разорвало.
        if not _send_all(*_char_inputs(ch)):
            return False
        time.sleep(0.002)
    return True
