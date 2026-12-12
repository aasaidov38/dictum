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


def _console_stream(handle: int, codec: str | None = None):  # noqa: ANN001, ANN202
    """Обернуть унаследованный дескриптор Windows в текстовый поток Python."""
    import io
    import msvcrt

    fd = msvcrt.open_osfhandle(handle, os.O_WRONLY)
    if codec is None:
        codec = "utf-8"
    return io.open(fd, "w", encoding=codec, errors="replace", buffering=1, closefd=False)


def _restore_std_streams() -> bool:
    """Вернуть stdout/stderr, унаследованные от терминала или от теста.

    Сборка — оконное приложение: Python считает, что стандартных потоков нет
    (sys.stdout is None), и `print` уходит в никуда. Но дескрипторы, которые
    передал родитель, обычно живы — их достаточно обернуть обратно, и вывод
    снова виден в терминале и, что важно, перенаправляется в файл или трубу.
    Поэтому сначала пробуем дескрипторы, и только потом — привязку к консоли
    вызывающего процесса (если дескрипторы не передали).

    Кодировка: в настоящую консоль пишем её текущей кодовой страницей (иначе
    кириллица превратится в мусор), в файл или трубу — UTF-8, чтобы результат
    читался без угадывания кодировки.
    """
    if not sys.platform.startswith("win"):
        return False
    # Если Python уже нашёл потоки, трогать их нельзя: чужой TextIOWrapper
    # закроет дескриптор при сборке мусора, и запись в файл или трубу пропадёт.
    need = {name: code for name, code in (("stdout", -11), ("stderr", -12))
            if getattr(sys, name) is None}
    if not need:
        return True
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        invalid = ctypes.c_void_p(-1).value
        console_cp = kernel32.GetConsoleOutputCP() or 65001
        streams = {}
        for name, code in need.items():
            handle = kernel32.GetStdHandle(code)
            if not handle or handle == invalid:
                continue
            # FILE_TYPE_CHAR (2) — настоящая консоль, остальное — труба или файл.
            is_console = kernel32.GetFileType(handle) == 2
            codec = f"cp{console_cp}" if is_console else "utf-8"
            streams[name] = _console_stream(handle, codec)
        if not streams:
            # Дескрипторов нет: может быть, у родителя есть консоль — привяжемся.
            if not kernel32.AttachConsole(ATTACH_PARENT_PROCESS):
                return False
            handle = kernel32.CreateFileW("CONOUT$", 0x40000000, 0x00000003, None, 3, 0, None)
            streams["stdout"] = _console_stream(handle, f"cp{console_cp}")
            streams.setdefault("stderr", streams["stdout"])
        for name, stream in streams.items():
            if getattr(sys, name) is None:
                setattr(sys, name, stream)
        return True
    except Exception:  # noqa: BLE001 - без потоков программа всё равно работает
        return False


def _prepare_frozen() -> None:
    global DATA
    exe_dir = Path(sys.executable).resolve().parent
    DATA = exe_dir / "data"
    DATA.mkdir(parents=True, exist_ok=True)
    # Без консоли (--windowed) stdout/stderr равны None: print() и logging не должны падать.
    if not _restore_std_streams():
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


def _confirm_update() -> None:
    """Первый запуск после обновления: отметить установленную версию.

    Обновление ставится отдельным сценарием, когда приложение уже закрыто,
    поэтому записать «что установлено» может только следующий старт. Ошибка
    тут ни на что не влияет: просто в следующий раз сверимся по хешам.
    """
    try:
        from dictum import update

        changed = update.confirm_installed()
        if changed:
            from dictum.daemon import LOG as _log

            _log.info("обновление до %s подтверждено", changed)
    except Exception:  # noqa: BLE001 - старт важнее учёта
        pass


def run(argv: list[str]) -> int:
    args = argv or ["serve"]
    if args[0] in DAEMON_COMMANDS or args[0].startswith("-"):
        _confirm_update()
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
