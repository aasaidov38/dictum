"""Точка входа для exe (PyInstaller) и запуска из исходников.

В собранном виде папка data рядом с exe — это и конфиг, и журнал, и модели,
и кэш Hugging Face. Переменные окружения нужно выставить ДО импорта
transformers/torch, поэтому этот файл ничего тяжёлого наверху не импортирует.
"""
from __future__ import annotations

import multiprocessing
import os
import sys
import traceback
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))
DATA: Path | None = None

DAEMON_COMMANDS = {"serve", "once", "file", "devices", "tray-check"}

ATTACH_PARENT_PROCESS = -1


def _attach_parent_console() -> bool:
    """Подхватить консоль вызывающего терминала, если она есть.

    Сборка — оконное приложение: своего окна консоли у неё нет, и `print`
    по умолчанию уходит в никуда. Но команды `dictum.exe devices`, `file`
    и `tray-check` печатают результат, ради которого их и запускают. Если
    программа стартовала из cmd или PowerShell, привязываемся к консоли
    родителя и пишем в неё; если родителя-терминала нет (двойной щелчок,
    автозапуск), привязка не удаётся и всё остаётся как было — тихий фон.

    Кодировку берём текущую у консоли: писать UTF-8 в консоль с кодовой
    страницей 866 нельзя — кириллица превратится в мусор.
    """
    if not sys.platform.startswith("win"):
        return False
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        if not kernel32.AttachConsole(ATTACH_PARENT_PROCESS):
            return False
        codepage = kernel32.GetConsoleOutputCP() or 65001
        encoding = f"cp{codepage}"
        sys.stdout = open("CONOUT$", "w", encoding=encoding, buffering=1, errors="replace")  # noqa: SIM115
        sys.stderr = open("CONOUT$", "w", encoding=encoding, buffering=1, errors="replace")  # noqa: SIM115
        return True
    except Exception:  # noqa: BLE001 - привязка к консоли не обязательна
        return False


def _prepare_frozen() -> None:
    global DATA
    exe_dir = Path(sys.executable).resolve().parent
    DATA = exe_dir / "data"
    DATA.mkdir(parents=True, exist_ok=True)
    # Без консоли (--windowed) stdout/stderr равны None: print() и logging не должны падать.
    if not _attach_parent_console():
        for name in ("stdout", "stderr"):
            if getattr(sys, name) is None:
                setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))
    os.environ.setdefault("HF_HOME", str(DATA / "hf"))
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")


def _crash(exc: BaseException) -> None:
    text = traceback.format_exc()
    if DATA is not None:
        try:
            from datetime import datetime

            with open(DATA / "dictum-crash.log", "a", encoding="utf-8") as f:
                f.write(f"--- {datetime.now():%Y-%m-%d %H:%M:%S} {type(exc).__name__}\n{text}\n")
        except OSError:
            pass
    try:
        sys.stderr.write(text)
    except Exception:  # noqa: BLE001
        pass


def run(argv: list[str]) -> int:
    args = argv or ["serve"]
    if args[0] in DAEMON_COMMANDS or args[0].startswith("-"):
        from dictum.daemon import main
    else:  # check, mic, engine, add, set, ... — команды dictum.cli
        from dictum.cli import main
    return main(args) or 0


if __name__ == "__main__":
    multiprocessing.freeze_support()
    if FROZEN:
        _prepare_frozen()
    try:
        code = run(sys.argv[1:])
    except SystemExit as e:
        raise
    except BaseException as e:  # noqa: BLE001
        if FROZEN:
            _crash(e)
            sys.exit(1)
        raise
    sys.exit(code)
