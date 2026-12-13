"""Командная строка Dictum: настройка провайдеров, проверка, демонстрация.

Пока это интерфейс разработчика; та же логика потом ляжет в окно настроек.
"""
from __future__ import annotations

import argparse
import getpass
import sys
import time
from pathlib import Path

from . import config as cfg_mod
from . import secure
from .cleanup import prompt
from .providers import ProviderError, complete, list_models


def _key_from_file(path: str) -> str:
    """Читает ключ из файла, чтобы он не проходил через чат и историю команд."""
    return Path(path).read_text(encoding="utf-8-sig").strip()


def _drop_key_file(path: str) -> None:
    try:
        Path(path).unlink()
    except OSError as e:
        _out(f"Не удалось удалить {path}: {e}")


def _out(text: str = "") -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass
    print(text)


def cmd_presets(_args: argparse.Namespace) -> int:
    _out("Доступные заготовки (id — для команды add):\n")
    for p in cfg_mod.PRESETS:
        _out(f"  {p['id']:<11} {p['label']:<22} {p['base_url']}")
        if p.get("note"):
            _out(f"  {'':<11} └ {p['note']}")
    return 0


def cmd_providers(_args: argparse.Namespace) -> int:
    cfg = cfg_mod.load()
    if not cfg["providers"]:
        _out("Профили не настроены. Добавьте: python -m dictum.cli add polza --model <модель>")
        return 0
    _out(f"Настройки: {cfg_mod.config_path()}\n")
    for p in cfg["providers"]:
        key_state = "ключ есть" if cfg["keys"].get(p["id"]) else "без ключа"
        _out(f"  {p['id']:<11} {p.get('kind','openai'):<9} {p.get('model','—'):<34} {key_state}")
        _out(f"  {'':<11} {p.get('base_url','')}")
        if p.get("proxy"):
            _out(f"  {'':<11} proxy: {p['proxy']}")
        if p.get("ca_bundle"):
            _out(f"  {'':<11} CA: {p['ca_bundle']}")
    _out(f"\nПорядок чистки: {cfg['routing'].get('cleanup') or 'автоматически (все включённые)'}")
    _out(f"Порядок структуры: {cfg['routing'].get('structure') or 'как в чистке'}")
    return 0


def cmd_add(args: argparse.Namespace) -> int:
    cfg = cfg_mod.load()
    key = args.key
    if args.key_file:
        key = _key_from_file(args.key_file)
    if not key and args.ask_key:
        key = getpass.getpass("API-ключ (ввод не отображается): ").strip()
    try:
        entry = cfg_mod.add_provider(cfg, args.preset, key=key, model=args.model or "")
    except KeyError as e:
        _out(str(e))
        return 2
    cfg_mod.save(cfg)
    if key:
        _out(f"Ключ сохранён в зашифрованном виде: {secure.mask(key)}")
    if args.key_file and args.delete_key_file:
        _drop_key_file(args.key_file)
    _out(f"Добавлен профиль {entry['id']} ({entry['base_url']}), модель: {entry['model'] or 'не выбрана'}")
    if not entry["model"]:
        _out(f"Выберите модель: python -m dictum.cli models {entry['id']}")
    return 0


def cmd_models(args: argparse.Namespace) -> int:
    cfg = cfg_mod.load()
    prof = cfg_mod.get_profile(cfg, args.id)
    if not prof:
        _out(f"Нет профиля {args.id}")
        return 2
    models = list_models(prof)
    if not models:
        _out("Список моделей не получен: проверьте ключ, адрес и доступ к сети.")
        return 1
    _out(f"Модели {prof.id} ({len(models)}):")
    for m in models[: args.limit]:
        _out("  " + m)
    if len(models) > args.limit:
        _out(f"  ... ещё {len(models) - args.limit}")
    return 0


def cmd_test(args: argparse.Namespace) -> int:
    cfg = cfg_mod.load()
    prof = cfg_mod.get_profile(cfg, args.id)
    if not prof:
        _out(f"Нет профиля {args.id}")
        return 2
    sample = "ну короче надо не в среду, а в четверг перезвонить Диме и ещё отправить отчёт"
    user = prompt.build_user(sample)
    t0 = time.perf_counter()
    try:
        text = complete(prof, prompt.SYSTEM_EDITOR, user, max_tokens=300)
    except ProviderError as e:
        _out(f"ОШИБКА: {e}")
        return 1
    ms = (time.perf_counter() - t0) * 1000
    _out(f"Провайдер: {prof.id} / {prof.model}   задержка: {ms:.0f} мс")
    _out(f"Вход:  {sample}")
    _out(f"Выход: {text}")
    return 0


def cmd_set(args: argparse.Namespace) -> int:
    """Меняет отдельные поля профиля: модель, прокси, корпоративный CA."""
    cfg = cfg_mod.load()
    entry = next((p for p in cfg["providers"] if p["id"] == args.id), None)
    if not entry:
        _out(f"Нет профиля {args.id}")
        return 2
    if args.model is not None:
        entry["model"] = args.model
    if args.proxy is not None:
        entry["proxy"] = args.proxy
    if args.ca is not None:
        entry["ca_bundle"] = args.ca
    new_key = args.key
    if args.key_file:
        new_key = _key_from_file(args.key_file)
    if new_key:
        cfg["keys"][args.id] = secure.encrypt_str(new_key)
        _out(f"Ключ обновлён: {secure.mask(new_key)}")
    if args.key_file and args.delete_key_file:
        _drop_key_file(args.key_file)
    if args.disable:
        entry["enabled"] = False
    if args.enable:
        entry["enabled"] = True
    cfg_mod.save(cfg)
    _out(f"Профиль {args.id} обновлён.")
    return 0


def cmd_route(args: argparse.Namespace) -> int:
    cfg = cfg_mod.load()
    order = [x.strip() for x in args.order.split(",") if x.strip()]
    unknown = [x for x in order if not any(p["id"] == x for p in cfg["providers"])]
    if unknown:
        _out(f"Неизвестные профили: {', '.join(unknown)}")
        return 2
    cfg["routing"][args.purpose] = order
    cfg_mod.save(cfg)
    _out(f"Порядок {args.purpose}: {' -> '.join(order)}")
    return 0


def cmd_update(args: argparse.Namespace) -> int:
    """Проверка и установка новой версии: update [--check] [--yes]."""
    from . import update as up

    cfg = cfg_mod.load()
    url = (args.url or "").strip() or None
    _out(f"Установлена версия {up.current_version()}.")
    info = up.check(cfg, url=url)
    if info.error:
        _out(f"Проверить не удалось: {info.error}")
        return 1
    if not info.available:
        _out("Новых версий нет.")
        return 0
    _out(f"Доступна версия {info.remote}." + (f" Опубликована {info.published}." if info.published else ""))
    if info.notes:
        _out("Что нового:\n" + "\n".join(f"  {line}" for line in info.notes.strip().splitlines()[:10]))
    plan = up.plan_update(info)
    if plan.needs_installer:
        _out(f"Требуется установщик: {plan.note}")
        link = str(info.installer.get("url") or info.url or "")
        if link:
            _out(f"Скачать: {link}")
        return 2
    if not plan.components:
        _out("Файлы уже совпадают с релизом — обновлять нечего.")
        return 0
    names = ", ".join(component.name for component in plan.components)
    _out(
        f"Скачать: {up.human_bytes(plan.download_bytes)} "
        f"(компоненты: {names}; модели не трогаем), заменить файлов: {plan.items}."
    )
    if args.check:
        return 0
    if not args.yes:
        _out("Дальше: приложение закроется, файлы заменятся, программа запустится снова.")
        try:
            answer = input("Продолжить? [д/н] ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return 1
        if answer not in {"д", "да", "y", "yes"}:
            _out("Отменено.")
            return 1
    last = [0.0]

    def on_progress(phase: str, done: int, total: int) -> None:
        if phase != "download" or not total:
            return
        percent = done * 100 // total
        if percent >= last[0] + 10 or done >= total:
            last[0] = percent
            _out(f"  {up.human_bytes(done)} из {up.human_bytes(total)} ({percent}%)")

    try:
        applied = up.update_now(cfg, url=url, on_progress=on_progress)
    except up.UpdateError as e:
        _out(f"Обновление не удалось: {e}")
        return 1
    _out(f"Готово к установке: {len(applied.files)} файлов, сценарий {applied.script}.")
    _out("Закройте Диктум (значок в трее → «Выход»): установка начнётся после выхода")
    _out("и программа запустится снова сама. Версия запишется после первого старта.")
    up.run_installer(applied)
    _out(f"Журнал установки: {applied.log}")
    return 0


def cmd_autostart(args: argparse.Namespace) -> int:
    """Показывает или меняет автозапуск при входе в Windows."""
    from . import autostart

    if args.state in (None, "status"):
        on = autostart.enabled()
        _out(f"Автозапуск: {'включён' if on else 'выключен'}")
        if on:
            _out(f"  в реестре: {autostart.current()}")
        _out(f"  для этого экземпляра: {autostart.command()}")
        return 0
    on = args.state == "on"
    try:
        autostart.set_enabled(on)
    except OSError as e:
        _out(f"ОШИБКА: {e}")
        return 1
    cfg = cfg_mod.load()
    cfg.setdefault("ui", {})["autostart"] = on
    cfg_mod.save(cfg)
    _out(f"Автозапуск {'включён' if on else 'выключен'}: {autostart.current() or 'записи нет'}")
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    from .demo import main as demo_main

    argv = ["--llm"] if args.llm else []
    return demo_main(argv)


def cmd_mic(args: argparse.Namespace) -> int:
    """Без аргумента показывает микрофоны, с индексом запоминает выбор."""
    from . import audio

    cfg = cfg_mod.load()
    current = cfg_mod.input_device(cfg)
    try:
        devices = audio.list_input_devices()
    except Exception as e:  # noqa: BLE001 - нет sounddevice или звуковой подсистемы
        _out(f"Список микрофонов недоступен: {e}")
        return 1

    if args.index is None:
        if not devices:
            _out("Микрофоны не найдены.")
            return 1
        for dev in devices:
            mark = ">" if current == dev["index"] else " "
            default = " (по умолчанию в системе)" if dev["default"] else ""
            _out(f"{mark} [{dev['index']:>2}] {dev['name']}  ({dev['rate']} Гц, каналов {dev['channels']}){default}")
        _out(f"\nВыбран: {current if current is not None else 'системный по умолчанию'}   (> отмечен выбранный)")
        _out("Выбрать: python -m dictum.cli mic <индекс>;  сбросить: mic default")
        return 0

    if args.index.lower() == "default":
        cfg_mod.set_input_device(cfg, None)
        cfg_mod.save(cfg)
        _out("Микрофон: системный по умолчанию.")
        return 0
    try:
        index = int(args.index)
    except ValueError:
        _out(f"Индекс должен быть числом или default, получено: {args.index}")
        return 2
    dev = next((d for d in devices if d["index"] == index), None)
    if dev is None:
        _out(f"Устройство {index} не найдено среди микрофонов (см. команду mic без аргументов).")
        return 2
    cfg_mod.set_input_device(cfg, index)
    cfg_mod.save(cfg)
    _out(f"Микрофон: [{index}] {dev['name']}")
    return 0


def cmd_engine(args: argparse.Namespace) -> int:
    cfg = cfg_mod.load()
    if args.name is None:
        cur = cfg["stt"].get("engine", "auto")
        _out(f"Движок распознавания: {cur}")
        if cur == "auto":
            _out("  auto: GigaAM, при сбое загрузки или работы откат на faster-whisper (с записью в журнал)")
        _out(f"Доступно: {', '.join(cfg_mod.ENGINES)}")
        return 0
    try:
        name = cfg_mod.set_engine(cfg, args.name)
    except ValueError as e:
        _out(str(e))
        return 2
    cfg_mod.save(cfg)
    _out(f"Движок распознавания: {name}")
    return 0


def cmd_fix(args: argparse.Namespace) -> int:
    """Свои замены слов: «гитхаб» -> «GitHub Enterprise» и подобное.

    Встроенный глоссарий знает общие термины, но не знает названий ваших
    проектов. Здесь они добавляются в cleanup.fixes и применяются раньше
    глоссария, то есть важнее него.
    """
    cfg = cfg_mod.load()
    fixes = cfg.setdefault("cleanup", {}).setdefault("fixes", {})
    if args.wrong is None:
        if not fixes:
            _out("Своих замен нет. Добавить: dictum.exe fix гитхаб GitHub")
            return 0
        for wrong, right in fixes.items():
            _out(f"{wrong} -> {right}")
        return 0
    if args.remove:
        if fixes.pop(args.wrong, None) is None:
            _out(f"Замены «{args.wrong}» не было")
            return 1
        cfg_mod.save(cfg)
        _out(f"Удалено: {args.wrong}")
        return 0
    if not args.right:
        _out("Укажите, как писать: dictum.exe fix гитхаб GitHub")
        return 2
    fixes[args.wrong] = args.right
    cfg_mod.save(cfg)
    _out(f"Добавлено: {args.wrong} -> {args.right}")
    return 0


def cmd_models(args: argparse.Namespace) -> int:
    """Веса моделей: статус, скачивание и установка из архива."""
    from . import models as models_mod
    from . import update as update_mod

    action = args.action
    if action == "status":
        if models_mod.has_models():
            size = update_mod.human_bytes(models_mod.models_size())
            _out(f"Модели на месте: {models_mod.installed_version() or 'набор без версии'}, {size}")
            _out(f"Папка: {models_mod.data_dir()}")
            return 0
        _out("Моделей нет. Скачать: dictum.exe weights download")
        return 1
    if action == "install":
        if not args.path:
            _out("Укажите архив: dictum.exe weights install Dictum-models.zip")
            return 2
        try:
            version = models_mod.install_from_archive(args.path)
        except models_mod.ModelsError as e:
            _out(str(e))
            return 1
        _out(f"Модели установлены: {version}")
        return 0
    # download
    try:
        manifest = models_mod.fetch_manifest(models_mod.manifest_url(cfg_mod.load()))
    except models_mod.ModelsError as e:
        _out(str(e))
        return 1
    _out(f"Набор {manifest.version}: {update_mod.human_bytes(manifest.bytes)}")
    last = [-1]

    def progress(done: int, total: int) -> None:
        percent = int(done * 100 / total) if total else 0
        if percent // 5 != last[0] // 5:
            last[0] = percent
            print(f"\r  скачано {percent}% из {update_mod.human_bytes(total)}", end="", flush=True)

    try:
        version = models_mod.download_and_install(manifest, on_progress=progress)
    except models_mod.ModelsError as e:
        _out("")
        _out(str(e))
        return 1
    _out("")
    _out(f"Модели установлены: {version}")
    return 0


def _log_warnings_to_console() -> None:
    """Предупреждения об откатах движка видны сразу, а не только в журнале."""
    import logging

    log = logging.getLogger("dictum")
    if any(getattr(h, "_dictum_check", False) for h in log.handlers):
        return
    h = logging.StreamHandler(sys.stdout)
    h.setLevel(logging.WARNING)
    h.setFormatter(logging.Formatter("  ! %(message)s"))
    h._dictum_check = True  # type: ignore[attr-defined]
    log.addHandler(h)


def cmd_check(args: argparse.Namespace) -> int:
    """Самопроверка: микрофон -> распознавание, с честным указанием, что проверено."""
    from . import audio
    from .stt import EngineError, build

    cfg = cfg_mod.load()
    _log_warnings_to_console()
    configured = cfg["stt"].get("engine", "auto")
    mic_checked = False

    if args.file:
        samples, sr = audio.load_wav(args.file)
        prepared = audio.for_asr(audio.Clip(samples=samples, sample_rate=sr))
        _out(f"Источник: файл {args.file}")
    elif args.dry:
        import numpy as np

        prepared = np.zeros(16000, dtype=np.float32)  # секунда тишины: проверяется только движок
        _out("Источник: секунда тишины (--dry)")
    else:
        device = cfg_mod.input_device(cfg)
        rec = audio.Recorder(device=device, sample_rate=None)
        _out(f"Микрофон: {device if device is not None else 'системный по умолчанию'}. "
             f"Говорите, запись {args.seconds:.1f} с...")
        try:
            rec.start()
            time.sleep(args.seconds)
            clip = rec.stop(tail_ms=0)
        except Exception as e:  # noqa: BLE001
            _out(f"ОШИБКА: микрофон не открылся: {e}")
            return 1
        finally:
            rec.close()
        mic_checked = True
        _out(f"Записано {clip.duration_ms:.0f} мс, пик {clip.peak:.3f}")
        if clip.peak < 0.002:
            _out("ОШИБКА: в записи тишина. Проверьте микрофон (команда mic) и громкость в Windows.")
            return 1
        prepared = audio.for_asr(clip)
        if len(prepared) < 160:
            _out("ОШИБКА: после обрезки тишины ничего не осталось.")
            return 1

    try:
        engine = build(cfg)
        t0 = time.perf_counter()
        engine.warmup()
        warm_s = time.perf_counter() - t0
        tr = engine.transcribe(prepared, audio.TARGET_SR)
    except EngineError as e:
        _out(f"ОШИБКА движка: {e}")
        return 1

    used = tr.engine
    inner = getattr(engine, "describe", lambda: engine.name)()
    _out(f"Движок: настроен {configured}, реально использован {used} ({inner})")
    _out(f"Время: загрузка {warm_s:.1f} с, распознавание {tr.ms:.0f} мс на {tr.audio_ms:.0f} мс записи (x{tr.speed})")
    if configured == "auto" and used != "gigaam":
        _out("  ! GigaAM не заработал, работает запасной движок (причина выше или в журнале)")
    if not mic_checked:
        _out("Микрофон НЕ проверялся: результат относится только к движку.")
    text = tr.text.strip()
    _out(f"Текст: {text if text else '(пусто)'}")
    if args.dry and not args.file:
        return 0  # пустой текст на тишине — норма
    return 0 if text else 1


def _try(label: str, fn) -> bool:  # noqa: ANN001
    """Выполняет проверку и печатает результат; при сбое — настоящую причину."""
    import traceback

    try:
        detail = fn()
    except Exception as e:  # noqa: BLE001 - диагностика не должна падать
        _out(f"  ✗ {label}: {type(e).__name__}: {e}")
        tail = traceback.format_exc().strip().splitlines()[-6:]
        for line in tail:
            _out(f"      {line}")
        return False
    _out(f"  ✓ {label}{f': {detail}' if detail else ''}")
    return True


def cmd_diagnose(_args: argparse.Namespace) -> int:
    """Проверка окружения по частям: что установлено, что грузится и почему нет.

    Задумана для разбора жалоб «не работает» без экрана: каждая подсистема
    проверяется отдельно, а при сбое печатается настоящая причина с типом
    исключения, а не общее «нужен пакет».
    """
    import os
    import platform
    import sys as _sys

    _out("Dictum: диагностика окружения")
    _out(f"  python {platform.python_version()}, {platform.machine()}, "
         f"{'сборка exe' if getattr(_sys, 'frozen', False) else 'запуск из исходников'}")
    _out(f"  данные: {cfg_mod.config_dir()}")
    _out(f"  stdout: {'есть' if _sys.stdout else 'нет'}, "
         f"stderr: {'есть' if _sys.stderr else 'нет'}")
    ok = True

    def check_imports() -> str:
        import numpy
        import torch

        parts = [f"torch {torch.__version__}", f"numpy {numpy.__version__}"]
        try:
            import transformers

            parts.append(f"transformers {transformers.__version__}")
            from transformers import AutoModelForTokenClassification, AutoTokenizer  # noqa: F401

            parts.append("AutoModelForTokenClassification ok")
        except ImportError as e:
            raise ImportError(f"transformers не импортируется: {e}") from e
        try:
            import gigaam  # noqa: F401

            parts.append("gigaam ok")
        except Exception as e:  # noqa: BLE001
            parts.append(f"gigaam НЕТ ({type(e).__name__})")
        return ", ".join(parts)

    ok &= _try("пакеты", check_imports)

    def check_models() -> str:
        root = cfg_mod.config_dir() / "models"
        whisper = root / "whisper"
        gigaam = root / "gigaam"
        hub = cfg_mod.config_dir() / "hf" / "hub" / "models--kontur-ai--sbert_punc_case_ru"
        have = []
        for name, path in (("whisper", whisper), ("gigaam", gigaam), ("пунктуация", hub)):
            if path.is_dir() and any(path.rglob("*")):
                size = sum(p.stat().st_size for p in path.rglob("*") if p.is_file()) / 1024 / 1024
                have.append(f"{name} {size:.0f} МБ")
            else:
                have.append(f"{name} НЕТ ({path})")
        return "; ".join(have)

    ok &= _try("веса на диске", check_models)

    def check_punct() -> str:
        from .cleanup import punctuate

        # Не is_available(): он глотает причину, а нужна именно она.
        model = punctuate._ensure()  # noqa: SLF001
        text = punctuate.restore("проверка связи как слышно")
        return f"{type(model.model).__name__}, «{text}»"

    ok &= _try("пунктуация", check_punct)

    def check_engine() -> str:
        import numpy as np

        from . import audio
        from .stt import build

        engine = build(cfg_mod.load())
        engine.warmup()
        tr = engine.transcribe(np.zeros(16000, dtype=np.float32) + 0.001, audio.TARGET_SR)
        return f"{engine.describe()}, {tr.ms:.0f} мс на секунду тишины"

    ok &= _try("распознавание", check_engine)

    def check_devices() -> str:
        import sounddevice

        return f"{len(sounddevice.query_devices())} устройств ввода-вывода"

    ok &= _try("аудио", check_devices)

    _out("Итог: " + ("всё в порядке" if ok else "есть сбои — см. строки с ✗"))
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dictum", description="Dictum — диктовка с чисткой текста")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("presets", help="список заготовок агрегаторов").set_defaults(func=cmd_presets)

    p = sub.add_parser("providers", help="показать настроенные профили")
    p.set_defaults(func=cmd_providers)

    p = sub.add_parser("add", help="добавить агрегатор из заготовки")
    p.add_argument("preset")
    p.add_argument("--key", default="")
    p.add_argument("--key-file", default="", help="файл с ключом: ключ не попадёт в историю команд")
    p.add_argument("--delete-key-file", action="store_true", help="удалить файл с ключом после сохранения")
    p.add_argument("--ask-key", action="store_true", help="запросить ключ скрытым вводом")
    p.add_argument("--model", default="")
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("models", help="получить список моделей провайдера")
    p.add_argument("id")
    p.add_argument("--limit", type=int, default=40)
    p.set_defaults(func=cmd_models)

    p = sub.add_parser("test", help="проверить профиль одним запросом")
    p.add_argument("id")
    p.set_defaults(func=cmd_test)

    p = sub.add_parser("set", help="изменить модель, прокси, CA или ключ профиля")
    p.add_argument("id")
    p.add_argument("--model")
    p.add_argument("--proxy")
    p.add_argument("--ca")
    p.add_argument("--key")
    p.add_argument("--key-file", default="")
    p.add_argument("--delete-key-file", action="store_true")
    p.add_argument("--disable", action="store_true")
    p.add_argument("--enable", action="store_true")
    p.set_defaults(func=cmd_set)

    p = sub.add_parser("route", help="задать порядок фолбэка")
    p.add_argument("purpose", choices=["cleanup", "structure"])
    p.add_argument("order", help="через запятую: polza,gptunnel,anthropic")
    p.set_defaults(func=cmd_route)

    p = sub.add_parser("mic", help="список микрофонов или выбор: mic 9 / mic default")
    p.add_argument("index", nargs="?", default=None)
    p.set_defaults(func=cmd_mic)

    p = sub.add_parser("engine", help="показать или задать движок распознавания")
    p.add_argument("name", nargs="?", default=None, help="auto | gigaam | whisper")
    p.set_defaults(func=cmd_engine)

    p = sub.add_parser("fix", help="свои замены слов: fix гитхаб GitHub")
    p.add_argument("wrong", nargs="?", default=None, help="как расслышали; пусто — показать список")
    p.add_argument("right", nargs="?", default=None, help="как писать правильно")
    p.add_argument("--remove", action="store_true", help="удалить замену")
    p.set_defaults(func=cmd_fix)

    p = sub.add_parser("weights", help="веса распознавания: статус, скачивание, установка")
    p.add_argument("action", nargs="?", choices=["status", "download", "install"],
                   default="status")
    p.add_argument("path", nargs="?", default=None, help="архив для install")
    p.set_defaults(func=cmd_models)

    p = sub.add_parser("diagnose", help="проверить окружение по частям и показать причины сбоев")
    p.set_defaults(func=cmd_diagnose)

    p = sub.add_parser("check", help="самопроверка: запись, распознавание, время, движок")
    p.add_argument("--seconds", type=float, default=3.0)
    p.add_argument("--dry", action="store_true", help="без микрофона: проверить только движок на тишине")
    p.add_argument("--file", default="", help="без микрофона: распознать готовый WAV")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("demo", help="прогнать примеры")
    p.add_argument("--llm", action="store_true")
    p.set_defaults(func=cmd_demo)

    p = sub.add_parser("update", help="проверить и поставить новую версию")
    p.add_argument("--check", action="store_true", help="только проверить, без скачивания")
    p.add_argument("--yes", action="store_true", help="не спрашивать подтверждения")
    p.add_argument("--url", default="", help="свой адрес манифеста (для проверки сборки)")
    p.set_defaults(func=cmd_update)

    p = sub.add_parser("autostart", help="показать, включить или выключить автозапуск")
    p.add_argument("state", nargs="?", choices=["status", "on", "off"], default="status")
    p.set_defaults(func=cmd_autostart)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
