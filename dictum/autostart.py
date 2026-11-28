"""Автозапуск при входе в Windows: значение в HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run.

Свой ключ пользователя выбран намеренно: он не требует прав администратора
и не засоряет общее меню «Автозагрузка» ярлыком в папке Startup — Windows
показывает то же самое в «Диспетчере задач → Автозагрузка» и позволяет
выключить запуск, не удаляя программу.
"""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

LOG = logging.getLogger(__name__)

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE = "Dictum"  # имя значения; в тестах подменяется на своё


def _python() -> Path:
    """Интерпретатор без окна консоли: pythonw.exe рядом с python.exe, если есть."""
    python = Path(sys.executable)
    windowless = python.with_name("pythonw.exe")
    return windowless if windowless.is_file() else python


def command() -> str:
    """Команда автозапуска ровно для этого экземпляра программы.

    Собранный exe запускается сам, из исходников — run_dictum.py; в обоих
    случаях аргумент serve прописан явно, чтобы автозапуск не зависел от
    значения по умолчанию.
    """
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable)
        # Из консольного exe автозапуск должен вести на оконный: иначе при входе
        # в Windows открывалось бы чёрное окно консоли.
        windowless = exe.with_name("dictum.exe")
        if windowless.is_file():
            exe = windowless
        return f'"{exe}" serve'
    script = Path(__file__).resolve().parent.parent / "run_dictum.py"
    if script.is_file():
        return f'"{_python()}" "{script}" serve'
    return f'"{_python()}" -m dictum.daemon serve'


def current() -> str:
    """Что записано в реестре сейчас ("" — автозапуска нет или реестр недоступен)."""
    if os.name != "nt":
        return ""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return str(winreg.QueryValueEx(key, VALUE)[0] or "")
    except OSError:
        return ""


def enabled() -> bool:
    return bool(current())


def set_enabled(on: bool) -> None:
    """Включает или выключает автозапуск.

    OSError — реестр закрыт политикой или недоступен; вызывающий должен сказать
    об этом пользователю, а не делать вид, что всё сработало.
    """
    if os.name != "nt":
        raise OSError("автозапуск поддерживается только в Windows")
    import winreg

    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if on:
            winreg.SetValueEx(key, VALUE, 0, winreg.REG_SZ, command())
            return
        try:
            winreg.DeleteValue(key, VALUE)
        except FileNotFoundError:
            pass


def sync(cfg: dict) -> None:
    """Приводит реестр в соответствие с настройкой: путь к папке мог измениться."""
    want = bool(cfg.get("ui", {}).get("autostart", False))
    have = current()
    try:
        if want and have != command():
            set_enabled(True)
            LOG.info("автозапуск включён: %s", command())
        elif not want and have:
            set_enabled(False)
            LOG.info("автозапуск выключен")
    except OSError as e:  # политика, запрет записи — работа продолжается без автозапуска
        LOG.warning("автозапуск не обновлён: %s", e)
