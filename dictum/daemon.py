"""Фоновая диктовка целиком: клавиша -> микрофон -> текст -> чистка -> вставка.

Запуск:
    python -m dictum.daemon serve        # слушать горячую клавишу
    python -m dictum.daemon once 3       # записать 3 секунды и показать результат
    python -m dictum.daemon file a.wav    # прогнать готовый файл, без микрофона
    python -m dictum.daemon devices      # список микрофонов
    python -m dictum.daemon tray-check   # проверить, добавляется ли значок в трей
"""
from __future__ import annotations

import argparse
import copy
import ctypes
import gc
import logging
import queue
import re
import sys
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from ctypes import wintypes
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import appstyle, audio, insert, languages, mictest, pipeline, update
from . import config as cfg_mod
from .hotkey import HotkeyListener, HotkeyPoller, HotkeySpec
from .mictest import MIC_TEST_SECONDS, SAVED_DEVICE
from .stt import AutoEngine, EngineError
from .stt import build as build_engine
from .stt import unload_engine, terms_from_config

LOG = logging.getLogger("dictum")

# Сколько вторая проверка микрофона ждёт первую, прежде чем отказать: закрытая
# пользователем проверка отменяется и отпускает микрофон за доли секунды, а
# настоящая работающая (до MIC_TEST_SECONDS) — повод ответить «занято».
MIC_TEST_WAIT_S = 1.5
# Сколько ждём конец прогрева выгружаемого движка при смене модели.
ENGINE_JOIN_TIMEOUT_S = 5.0
# Как часто приложение само заглядывает за обновлением при старте.
UPDATE_CHECK_EVERY_S = 24 * 3600
# Сколько времени команда «удали последнее слово» помнит прошлую вставку.
LAST_INSERT_TTL_S = 120.0


# --- мелкие помощники -----------------------------------------------------

def _beep(kind: str, enabled: bool = True) -> None:
    """Короткие сигналы: не отвлекают, но понятно, что запись идёт."""
    if not enabled:
        return
    try:
        import winsound

        if kind == "start":
            winsound.Beep(1400, 25)
        elif kind == "stop":
            winsound.Beep(950, 25)
        elif kind == "error":
            winsound.Beep(320, 140)
    except Exception:  # noqa: BLE001 - звук не должен ломать диктовку
        pass


def setup_logging(verbose: bool = False) -> None:
    path = cfg_mod.config_dir() / "dictum.log"
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")
    root = logging.getLogger()
    # Свои сообщения — подробно, чужие библиотеки — только предупреждения:
    # иначе журнал тонет в отладке HTTP и загрузки моделей.
    root.setLevel(logging.INFO)
    logging.getLogger("dictum").setLevel(logging.DEBUG if verbose else logging.INFO)
    for noisy in ("httpx", "httpcore", "urllib3", "huggingface_hub", "faster_whisper", "filelock"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    if not any(isinstance(h, logging.FileHandler) for h in root.handlers):
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fh = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
            fh.setFormatter(fmt)
            root.addHandler(fh)
        except OSError as e:
            # Журнал — удобство, а не условие работы: без него диктовка живёт.
            print(f"журнал недоступен ({e}), пишу только в консоль")
    console = next((h for h in root.handlers
                    if isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler)), None)
    if console is None:
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(fmt)
        sh.setLevel(logging.DEBUG if verbose else logging.WARNING)
        root.addHandler(sh)
    else:
        console.setLevel(logging.DEBUG if verbose else logging.WARNING)


def style_for(cfg: dict, title: str, process: str = "") -> tuple[str, str]:
    """Профиль чистки по активному окну: процесс важнее заголовка."""
    return appstyle.style_for(cfg, process, title)


def _erase_count(content: str) -> int:
    """Сколько Backspace'ов стереть последнее слово с хвостовыми пробелами."""
    s = str(content or "")
    stripped = s.rstrip(" \t\r\n")
    trailing = len(s) - len(stripped)
    m = re.search(r"\S+$", stripped)
    if not m:
        return 0
    return trailing + (len(stripped) - m.start())


# --- основная служба ------------------------------------------------------

class DictationDaemon:
    def __init__(self, cfg: dict | None = None, *, dry: bool = False) -> None:
        self.cfg = cfg if cfg is not None else cfg_mod.load()
        self.dry = dry
        self.engine = build_engine(self.cfg)
        # История диктовок: в сухом прогоне её не трогаем, чтобы проверки не
        # мусорили в рабочей папке пользователя.
        self.history = None
        history_cfg = self.cfg.get("history", {}) or {}
        if not dry and history_cfg.get("enabled", True):
            from .history import open_history

            self.history = open_history(keep=int(history_cfg.get("keep", 100)))
        # Поколение движка растёт при каждой смене модели. Фоновый прогрев
        # запоминает своё и тихо уходит, если оно устарело; восстановление после
        # сбоя не перезаписывает чужой, более новый движок.
        self._engine_gen = 0
        self._engine_lock = threading.RLock()
        self._warmup_thread: threading.Thread | None = None
        self.recorder = audio.Recorder(
            device=cfg_mod.input_device(self.cfg),
            sample_rate=None,
            stream_idle_s=float(self.cfg.get("ui", {}).get("stream_idle_s", 30)),
        )
        self.queue: queue.Queue[tuple[audio.Clip, int, str, bool]] = queue.Queue(maxsize=3)
        self._recording = False
        self._discard = False
        self._stop_ts = 0.0
        self._worker: threading.Thread | None = None
        self._hotkey: HotkeyListener | HotkeyPoller | None = None
        self._translate_hotkey: HotkeyListener | HotkeyPoller | None = None
        self._translate_spec: HotkeySpec | None = None
        self._hotkey_lock = threading.Lock()
        self._rec_translate = False  # запись начата клавишей перевода
        self._last_insert: dict | None = None  # для «удали последнее слово»
        self.ui = None  # UiBridge или None; сюда демон шлёт события через post()
        # Защита от горячей клавиши — счётчик, а не флаг: ею пользуются сразу
        # двое (назначение клавиши в окне и проверка микрофона), и завершение
        # одного не должно снимать защиту другого.
        self._capture_lock = threading.Lock()
        self._capture_count = 0
        self._hotkey_capture_held = False  # держит ли защиту именно on_capture
        # Запись и защита меняются под одним замком: иначе клавиша успевает
        # начать запись между «проверкой флага» и «отменой текущей записи».
        self._rec_lock = threading.RLock()
        self._mic_test_lock = threading.Lock()  # одна проверка микрофона за раз
        self._level_stop: threading.Event | None = None
        self.min_ms = int(self.cfg.get("ui", {}).get("min_utterance_ms", 300))
        # Обновление: одна загрузка за раз, готовая к установке подготовка и
        # штатный выход (его даёт run_forever через quit_event).
        self._update_lock = threading.Lock()
        self._applied: update.Applied | None = None
        self._quit_cb = None
        self._update_thread: threading.Thread | None = None

    # --- защита от горячей клавиши ---------------------------------------

    @property
    def _ui_capture(self) -> bool:
        """Идёт ли окно, которому горячая клавиша мешать не должна."""
        return self._capture_count > 0

    def _capture_enter(self) -> None:
        with self._capture_lock:
            self._capture_count += 1

    def _capture_exit(self) -> None:
        with self._capture_lock:
            self._capture_count = max(0, self._capture_count - 1)

    @contextmanager
    def _capture_guard(self):  # noqa: ANN202
        """Защита от горячей клавиши на время проверки микрофона.

        Защита ставится ДО отмены идущей записи и под тем же замком, что и
        on_start: иначе клавиша успевает начать запись между отменой и
        установкой флага, и recorder.close() закрыл бы её из-под ног.
        """
        with self._rec_lock:
            self._capture_enter()
            try:
                if self._recording:
                    self.on_cancel()
            except BaseException:
                self._capture_exit()
                raise
        try:
            yield
        finally:
            self._capture_exit()

    # --- жизненный цикл ---------------------------------------------------

    def warmup(self) -> None:
        with self._engine_lock:
            gen, engine = self._engine_gen, self.engine
            thread = threading.Thread(target=self._warmup, args=(gen, engine), daemon=True)
            self._warmup_thread = thread
            thread.start()

    def reload_models(self) -> None:
        """Веса скачались из окна загрузки: новый движок видит их и греется."""
        with self._engine_lock:
            old = self.engine
            self.engine = build_engine(self.cfg)
            self._engine_gen += 1
        unload_engine(old)
        self.warmup()

    def _warmup(self, gen: int | None = None, engine=None) -> None:  # noqa: ANN001
        if gen is None:
            gen = self._engine_gen
        if engine is None:
            engine = self.engine
        if gen != self._engine_gen:  # движок уже сменили, пока поток стартовал
            return
        t0 = time.perf_counter()
        try:
            engine.warmup()  # noqa: SLF001 - у движков это часть контракта
            if gen != self._engine_gen:
                return
            LOG.info("движок готов: %s за %.1f с", getattr(engine, "describe", lambda: engine.name)(),
                     time.perf_counter() - t0)
        except Exception as e:  # noqa: BLE001
            if gen != self._engine_gen:
                return  # выгруженный движок не поднялся — это ожидаемо, не ошибка
            LOG.error("движок не поднялся: %s", e)
        # Модель пунктуации весит сотни мегабайт: грузим её заранее, иначе
        # первая диктовка после старта ждёт десять секунд.
        if gen != self._engine_gen:
            return
        self._warmup_punctuation(gen)

    def _warmup_punctuation(self, gen: int | None = None) -> None:
        """Грузит модель пунктуации, если она включена. Ошибки не фатальны.

        gen — поколение движка для фонового прогрева: если оно устарело,
        тяжёлую загрузку не начинаем (новый прогрев сделает это сам).
        """
        try:
            from .cleanup import punctuate

            mode = str(self.cfg.get("cleanup", {}).get("punctuate", "auto"))
            if mode == "off":
                return
            if gen is not None and gen != self._engine_gen:
                return
            t1 = time.perf_counter()
            thread = punctuate.prefetch()
            if hasattr(thread, "join"):
                thread.join()
            state = "готова" if punctuate.is_available() else "недоступна"
            LOG.info("пунктуация %s за %.1f с", state, time.perf_counter() - t1)
        except Exception as e:  # noqa: BLE001 - без пунктуации диктовка работает
            LOG.warning("пунктуация не поднялась: %s", e)

    def _beep(self, kind: str) -> None:
        _beep(kind, bool(self.cfg.get("ui", {}).get("sounds", True)))

    def _emit(self, event: dict) -> None:
        ui = self.ui
        if ui is None:
            return
        try:
            ui.post(event)
        except Exception as e:  # noqa: BLE001 - интерфейс не должен ломать диктовку
            LOG.debug("событие UI не доставлено: %s", e)

    def _watchdog(self) -> None:
        """Тикает автомат хука: окно второго тапа и таймаут. Poller тикает сам."""
        while True:
            time.sleep(0.1)
            hotkey = self._hotkey
            if isinstance(hotkey, HotkeyListener):
                try:
                    hotkey.poll()
                except Exception:  # noqa: BLE001
                    LOG.exception("сбой сторожа клавиши")

    def _build_hotkey(self) -> tuple[HotkeySpec, HotkeyListener | HotkeyPoller]:
        cfg_ui = self.cfg.get("ui", {})
        spec = HotkeySpec.parse(
            cfg_ui.get("hotkey") or "alt_r",
            mode=cfg_ui.get("mode", "auto"),
            max_hold_s=float(cfg_ui.get("max_hold_s", 120)),
            tap_ms=int(cfg_ui.get("tap_ms", 350)),
            double_tap_ms=int(cfg_ui.get("double_tap_ms", 450)),
        )
        if cfg_ui.get("hotkey_backend") == "hook":
            hotkey = HotkeyListener(
                spec, self.on_start, self.on_stop, self.on_cancel, on_latch=self.on_latch
            )
        else:
            hotkey = HotkeyPoller(
                spec, self.on_start, self.on_stop, self.on_cancel,
                ignore=lambda: insert.is_inserting() or self._ui_capture,
                on_latch=self.on_latch,
            )
        return spec, hotkey

    def _build_translate_hotkey(self, main_spec: HotkeySpec):
        """Отдельная клавиша перевода; (None, None) — выключена или совпала с основной."""
        tr = self.cfg.get("translate", {}) or {}
        if not tr.get("enabled", False):
            return None, None
        text = str(tr.get("hotkey") or "").strip()
        if not text:
            LOG.warning("перевод включён, но клавиша не задана — перевод выключен")
            return None, None
        cfg_ui = self.cfg.get("ui", {})
        try:
            spec = HotkeySpec.parse(
                text,
                mode=cfg_ui.get("mode", "auto"),
                max_hold_s=float(cfg_ui.get("max_hold_s", 120)),
                tap_ms=int(cfg_ui.get("tap_ms", 350)),
                double_tap_ms=int(cfg_ui.get("double_tap_ms", 450)),
            )
        except ValueError as e:
            LOG.warning("клавиша перевода не разобрана (%s) — перевод выключен", e)
            return None, None
        if tuple(sorted(spec.keys)) == tuple(sorted(main_spec.keys)):
            LOG.warning("клавиша перевода совпадает с основной — перевод выключен")
            return None, None
        on_start = lambda: self.on_start(translate=True)  # noqa: E731
        if cfg_ui.get("hotkey_backend") == "hook":
            hotkey = HotkeyListener(
                spec, on_start, self.on_stop, self.on_cancel, on_latch=self.on_latch
            )
        else:
            hotkey = HotkeyPoller(
                spec, on_start, self.on_stop, self.on_cancel,
                ignore=lambda: insert.is_inserting() or self._ui_capture,
                on_latch=self.on_latch,
            )
        return spec, hotkey

    def reload_hotkey(self) -> None:
        """Пересобирает горячие клавиши из self.cfg (после сохранения настроек)."""
        with self._hotkey_lock:
            for old in (self._hotkey, self._translate_hotkey):
                if old is not None:
                    old.stop()
            if self._recording:
                self.on_cancel()
            spec, self._hotkey = self._build_hotkey()
            self._hotkey.start()
            self._translate_spec, self._translate_hotkey = self._build_translate_hotkey(spec)
            if self._translate_hotkey is not None:
                self._translate_hotkey.start()
        LOG.info("клавиша применена: %s (%s)", "+".join(spec.keys), spec.mode)
        if self._translate_spec is not None:
            LOG.info("перевод по клавише: %s", "+".join(self._translate_spec.keys))

    def start(self) -> None:
        cfg_ui = self.cfg.get("ui", {})
        self._worker = threading.Thread(target=self._work_loop, daemon=True)
        self._worker.start()
        with self._hotkey_lock:
            spec, self._hotkey = self._build_hotkey()
            self._hotkey.start()
            self._translate_spec, self._translate_hotkey = self._build_translate_hotkey(spec)
            if self._translate_hotkey is not None:
                self._translate_hotkey.start()
        threading.Thread(target=self._watchdog, daemon=True).start()
        self.warmup()
        LOG.info(
            "готов: клавиша %s (%s), движок %s, вставка %s",
            "+".join(spec.keys), spec.mode, getattr(self.engine, "describe", lambda: self.engine.name)(),
            cfg_ui.get("insert_mode", "auto"),
        )

    def _start_ui(self, quit_event: threading.Event):  # noqa: ANN202
        """Поднимает UI-мост; None — тихий режим (UI выключен или не запустился)."""
        cfg_ui = self.cfg.get("ui", {})
        if not (cfg_ui.get("tray") or cfg_ui.get("overlay")):
            return None
        try:
            from dictum.ui import UiActions, UiBridge  # ленивый импорт: ядро живёт и без пакета

            def on_save(cfg: dict) -> None:
                before_engine = str(self.cfg.get("stt", {}).get("engine", "auto")).lower()
                before_device = cfg_mod.input_device(self.cfg)
                before_punct = str(self.cfg.get("cleanup", {}).get("punctuate", "auto"))
                before_terms = terms_from_config(self.cfg)
                cfg_mod.save(cfg)
                self.cfg = cfg
                self.min_ms = int(cfg.get("ui", {}).get("min_utterance_ms", 300))
                self.reload_hotkey()
                # Настройки применились — теперь приводим память в соответствие:
                # выбранный движок один, выключенная пунктуация не держит веса.
                self._apply_engine_change(before_engine, before_terms)
                self._apply_device_change(before_device)
                self._apply_punctuation_change(before_punct)
                self._emit({"type": "config", "cfg": cfg})

            self._quit_cb = quit_event.set
            actions = UiActions(
                on_quit=quit_event.set, on_save=on_save, on_capture=self.on_capture,
                run_mic_test=self._run_mic_test,
                check_updates=self.check_updates,
                install_update=self.install_update,
                restart_for_update=self.restart_for_update,
                history_retry=self.retry_history if self.history is not None else None,
                models_ready=self.reload_models,
            )
            return UiBridge(self.cfg, actions)
        except Exception:  # noqa: BLE001
            LOG.exception("интерфейс не запустился, работаю в тихом режиме")
            return None

    # --- обновления ---------------------------------------------------------

    @staticmethod
    def _update_summary(info: update.UpdateInfo) -> dict:
        """Плоский словарь для UI: окно не должно знать про dataclass'ы update."""
        summary = {
            "current": info.current,
            "version": info.remote if info.available else "",
            "available": bool(info.available),
            "notes": info.notes,
            "url": info.url,
            "error": info.error,
            "bytes": 0,
            "needs_installer": False,
            "can_install": False,
            "models_changed": False,
            "note": "",
            "installer_url": str((info.installer or {}).get("url") or info.url or ""),
        }
        if not info.available:
            return summary
        summary["models_changed"] = bool(info.models_changed)
        try:
            plan = update.plan_update(info)
        except Exception as e:  # noqa: BLE001 - без плана показываем хотя бы версию
            LOG.warning("план обновления не построен: %s", e)
            return summary
        summary.update(
            bytes=int(plan.download_bytes),
            needs_installer=bool(plan.needs_installer),
            can_install=bool(plan.components) and not plan.needs_installer,
            note=plan.note,
        )
        return summary

    def check_updates(self) -> dict:
        """Проверяет версию синхронно (кнопка в окне зовёт её из своего потока).

        Результат и возвращается, и уходит событием «update»: окно может быть
        закрыто к моменту ответа, и тогда мост запомнит событие для следующего
        открытия. Не бросает: update.check сам превращает сбои в info.error.
        """
        try:
            info = update.check(self.cfg)
            summary = self._update_summary(info)
        except Exception as e:  # noqa: BLE001 - проверка не должна ронять поток UI
            LOG.exception("проверка обновлений упала")
            summary = {"available": False, "error": f"проверка не удалась: {e}",
                       "current": update.current_version(), "version": ""}
        if not summary.get("error"):
            # Метку ставим только за удачную проверку: офлайн-старт не должен
            # на сутки отключать следующую попытку.
            self._save_last_check()
        self._emit({"type": "update", "info": summary})
        return summary

    def _save_last_check(self) -> None:
        try:
            state = update.load_state()
            state["last_check"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            update.save_state(state)
        except OSError as e:  # noqa: BLE001 - метка не критична
            LOG.debug("метка проверки обновлений не записана: %s", e)

    def _update_due(self) -> bool:
        """Пора ли проверять: включено, не из исходников, прошли сутки."""
        if not (self.cfg.get("update") or {}).get("check_on_start", True):
            return False
        if not update.is_frozen():
            return False  # из исходников обновлять нечего — тихо пропускаем
        raw = str(update.load_state().get("last_check") or "")
        try:
            last = datetime.fromisoformat(raw)
        except ValueError:
            return True  # метки нет или она испорчена
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - last).total_seconds()
        return age < 0 or age >= UPDATE_CHECK_EVERY_S  # «из будущего» — часы сбились

    def check_updates_on_start(self) -> threading.Thread | None:
        """Фоновая проверка при старте. Возвращает поток (или None, если не нужна)."""
        try:
            if not self._update_due():
                return None
        except Exception as e:  # noqa: BLE001
            LOG.debug("решение о проверке обновлений не принято: %s", e)
            return None
        thread = threading.Thread(target=self.check_updates, name="update-check", daemon=True)
        self._update_thread = thread
        thread.start()
        return thread

    def install_update(self, on_progress=None) -> update.Applied:  # noqa: ANN001
        """Скачивает и готовит обновление; зовётся из фонового потока окна.

        Прогресс и итог уходят событиями. Ошибка превращается в «update-error»
        с человеческим текстом (окно показывает его в статусе) и поднимается
        дальше как UpdateError — вызывающий поток её просто проглатывает.
        """
        if not self._update_lock.acquire(blocking=False):
            raise update.UpdateError("обновление уже скачивается")
        try:
            if not update.is_frozen():
                # Проверяем до загрузки: update_now иначе скачал бы гигабайты и
                # только потом отказал в подготовке установки.
                raise update.UpdateError(
                    "приложение запущено из исходников — обновление ставится только на собранную копию")

            def progress(phase: str, done: int, total: int) -> None:
                self._emit({"type": "update-progress", "phase": phase, "done": done, "total": total})
                if on_progress is not None:
                    on_progress(phase, done, total)

            applied = update.update_now(self.cfg, on_progress=progress)
            self._applied = applied
            size = 0
            try:  # размер для подписи; сбой подсчёта не повод терять готовое обновление
                tree = Path(applied.base) / "tree"
                size = sum((tree / rel).stat().st_size for rel in applied.files
                           if (tree / rel).is_file())
            except Exception:  # noqa: BLE001
                pass
            self._emit({"type": "update-ready", "version": applied.version,
                        "files": len(applied.files), "bytes": size, "log": str(applied.log)})
            return applied
        except update.UpdateError as e:
            self._emit({"type": "update-error", "message": str(e)})
            raise
        except Exception as e:  # noqa: BLE001 - в UI уходит понятный текст, подробности в журнал
            LOG.exception("обновление не подготовлено")
            message = f"обновление не удалось: {e}"
            self._emit({"type": "update-error", "message": message})
            raise update.UpdateError(message) from e
        finally:
            self._update_lock.release()

    def restart_for_update(self, applied: update.Applied | None = None) -> bool:
        """Запускает сценарий установки и штатно закрывает приложение.

        Порядок важен: сначала сценарий (он стоит и ждёт выхода процесса), потом
        выход. Процесс не убиваем — выход идёт тем же путём, что и из трея, и
        закрывает клавишу, микрофон и окна как обычно. False — запуск не вышел,
        приложение продолжает работать.
        """
        applied = applied or self._applied
        if applied is None:
            self._emit({"type": "update-error", "message": "нет подготовленного обновления"})
            return False
        try:
            update.run_installer(applied)
        except update.UpdateError as e:
            self._emit({"type": "update-error", "message": str(e)})
            return False
        except Exception as e:  # noqa: BLE001 - не ломаем Tk-поток
            LOG.exception("сценарий установки не запустился")
            self._emit({"type": "update-error", "message": f"установка не запустилась: {e}"})
            return False
        quit_cb = self._quit_cb
        if quit_cb is not None:
            quit_cb()
        return True

    # --- проверка микрофона и применение настроек --------------------------

    def on_capture(self, value: bool) -> None:
        """UI сообщает: начато/закончено назначение горячей клавиши.

        Контракт прежний (True/False от окна), но защиту это окно держит не
        «флагом», а своим вкладом в счётчик: повторное True не накапливается,
        а False без предшествующего True (окно шлёт его при каждом закрытии)
        не снимает защиту проверки микрофона.
        """
        with self._capture_lock:
            want = bool(value)
            if want == self._hotkey_capture_held:
                return
            self._hotkey_capture_held = want
            self._capture_count = max(0, self._capture_count + (1 if want else -1))

    def _run_mic_test(self, on_level, on_phase, device=SAVED_DEVICE, cancel=None):  # noqa: ANN001, ANN202
        """Записывает несколько секунд и пробует распознать.

        Вызывается из окна проверки (отдельный поток). Микрофон на время
        проверки забирается у обычной записи: поток открывает наш Recorder,
        а не тот, что ждёт горячую клавишу.

        device — микрофон, выбранный в окне (может быть ещё не сохранён);
        None означает «системный по умолчанию», а если параметр не передан —
        берётся сохранённый из настроек. cancel — событие закрытия окна:
        проверяется между шагами, запись прерывается и микрофон отпускается.
        Одновременно идёт одна проверка; вторая получает отчёт «занято».
        """
        def stopped(text: str):  # noqa: ANN202
            return mictest.MicReport(seconds=0.0, sample_rate=0, level_db=-120.0,
                                     peak_db=-120.0, error=text)

        if not self._mic_test_lock.acquire(timeout=MIC_TEST_WAIT_S):
            return stopped("Идёт другая проверка микрофона — дождитесь её окончания.")
        try:
            if cancel is not None and cancel.is_set():
                return stopped("Проверка отменена.")
            seconds = MIC_TEST_SECONDS
            with self._capture_guard():
                if device is SAVED_DEVICE:
                    device = cfg_mod.input_device(self.cfg)
                self.recorder.close()
                recorder = audio.Recorder(device=device)
                on_phase(f"Записываю {seconds:.0f} секунды…")
                try:
                    recorder.start()
                except Exception as e:  # noqa: BLE001 - причина важна пользователю
                    LOG.warning("проверка микрофона: не открылся: %s", e)
                    return stopped(audio.describe_error(e))
                try:
                    started = time.monotonic()
                    while time.monotonic() - started < seconds:
                        if cancel is not None and cancel.is_set():
                            return stopped("Проверка отменена.")
                        on_level(recorder.level)
                        time.sleep(0.05)
                    clip = recorder.stop(tail_ms=100)
                finally:
                    recorder.close()
                report = mictest.analyze(clip.samples, clip.sample_rate, xruns=clip.xruns)
                if report.verdict == "silent":
                    return report
                samples = audio.for_asr(clip)
                if len(samples) < 160:
                    return report
                if cancel is not None and cancel.is_set():
                    return stopped("Проверка отменена.")
                on_phase("Распознаю…")
                try:
                    return mictest.attach_text(report, self._transcribe(samples).text)
                except Exception as e:  # noqa: BLE001 - уровень важнее текста
                    LOG.warning("проверка микрофона: распознавание не удалось: %s", e)
                    return report
        finally:
            self._mic_test_lock.release()

    def _apply_engine_change(self, before: str, before_terms: list[str] | None = None) -> None:
        """Смена модели (или подсказки-терминов): старая выгружается до прогрева новой.

        Иначе на пике в памяти оказываются обе модели (по 400–900 МБ), и
        переход на «лёгкий» Whisper только увеличивает потребление.
        Терминов это тоже касается: Whisper получает их при создании, и живой
        движок со старым списком сам их не обновит.
        """
        after = str(self.cfg.get("stt", {}).get("engine", "auto")).lower()
        terms_changed = (before_terms is not None and after != "gigaam"  # GigaAM подсказку не принимает
                         and before_terms != terms_from_config(self.cfg))
        if after == before and not terms_changed:
            return
        if after == before:
            LOG.info("термины распознавателя изменились, пересоздаю движок %s", after)
        else:
            LOG.info("движок: %s -> %s, пересоздаю", before, after)
        # Новый движок создаётся лениво (веса не грузит), поэтому подменяем его
        # сразу: диктовка в этот момент не остаётся без движка. Старый
        # выгружается и дожидается конца своего прогрева ДО прогрева нового.
        new = build_engine(self.cfg)
        with self._engine_lock:
            old, self.engine = self.engine, new
            self._engine_gen += 1
            old_warmup = self._warmup_thread
        unload_engine(old)
        if old_warmup is not None and old_warmup is not threading.current_thread():
            old_warmup.join(ENGINE_JOIN_TIMEOUT_S)
            if old_warmup.is_alive():
                LOG.warning("прогрев прежнего движка ещё идёт; он остановится сам, как только дочитает веса")
        gc.collect()
        self.warmup()

    def _apply_device_change(self, before) -> None:  # noqa: ANN001
        after = cfg_mod.input_device(self.cfg)
        if after == before:
            return
        if self._recording:
            self.on_cancel()
        self.recorder.close()
        self.recorder = audio.Recorder(
            device=after,
            sample_rate=None,
            stream_idle_s=float(self.cfg.get("ui", {}).get("stream_idle_s", 30)),
        )
        LOG.info("микрофон: %s -> %s", before, after)

    def _apply_punctuation_change(self, before: str) -> None:
        after = str(self.cfg.get("cleanup", {}).get("punctuate", "auto"))
        if after == before:
            return
        from .cleanup import punctuate

        if after.lower() == "off":
            if punctuate.unload():
                LOG.info("пунктуация выключена — модель выгружена из памяти")
        else:
            punctuate.enable()  # после выключения загрузка запрещена до явного включения
            self._warmup_punctuation()

    def run_forever(self, ui: bool = True) -> int:
        quit_event = threading.Event()
        try:
            self.start()
            bridge = self._start_ui(quit_event) if ui else None
            if bridge is not None:
                self.ui = bridge
                self.check_updates_on_start()  # событие ляжет в очередь до старта Tk
                # Выход из трея: будим главный поток, он стоит в bridge.start().
                threading.Thread(
                    target=lambda: (quit_event.wait(), bridge.stop()), daemon=True
                ).start()
                try:
                    bridge.start()  # блокирует главный поток (tkinter mainloop)
                except Exception:  # noqa: BLE001
                    LOG.exception("интерфейс упал, продолжаю в тихом режиме")
                    self.ui = None
                else:
                    return 0  # окно закрыто или пришёл quit — выходим
            quit_event.wait()  # тихий режим: живём до Ctrl+C или выхода
        except KeyboardInterrupt:
            LOG.info("остановлено пользователем")
        finally:
            self._level_stop_set()
            try:
                with self._hotkey_lock:
                    for hotkey in (self._hotkey, self._translate_hotkey):
                        if hotkey:
                            hotkey.stop()
            finally:
                self.recorder.close()
        return 0

    # --- события клавиши --------------------------------------------------

    def _level_stop_set(self) -> None:
        ev, self._level_stop = self._level_stop, None
        if ev is not None:
            ev.set()

    def _level_loop(self, stop: threading.Event) -> None:
        while not stop.wait(0.04):
            self._emit({"type": "level", "value": float(self.recorder.level)})

    def on_start(self, translate: bool = False) -> None:
        # Под замком записи: проверка защиты и открытие микрофона неделимы
        # относительно проверки микрофона, которая ставит защиту и отменяет запись.
        with self._rec_lock:
            self._start_locked(translate)

    def _start_locked(self, translate: bool = False) -> None:
        if self._recording:
            return
        # Идёт назначение клавиши или проверка микрофона: это не диктовка.
        # Проверяем здесь, а не только в poller-е — хук (hotkey_backend="hook")
        # про флаг не знает.
        if self._ui_capture:
            return
        # Вставка посылает Ctrl/Shift — это не нажатие пользователя.
        if insert.is_inserting():
            return
        if self.queue.full():
            LOG.warning("очередь занята — нажатие пропущено")
            self._beep("error")
            self._emit({"type": "state", "value": "error", "detail": "очередь занята"})
            return
        try:
            self.recorder.start()
        except Exception as e:  # noqa: BLE001
            LOG.error("микрофон не открылся: %s", e)
            self._beep("error")
            self._emit({"type": "state", "value": "error", "detail": "микрофон не открылся"})
            return
        self._recording = True
        self._discard = False
        self._rec_translate = translate
        self._beep("start")
        detail = ""
        if translate:
            target = str((self.cfg.get("translate") or {}).get("target") or "en")
            detail = f"Перевод → {languages.label(target)}"
        self._emit({"type": "state", "value": "listening", "detail": detail})
        self._level_stop_set()
        stop = self._level_stop = threading.Event()
        threading.Thread(target=self._level_loop, args=(stop,), daemon=True).start()

    def on_latch(self) -> None:
        if self._recording:
            self._emit({"type": "latch", "value": True})

    def on_cancel(self) -> None:
        if not self._recording:
            return
        self._discard = True
        self._rec_translate = False
        self._recording = False
        self._level_stop_set()
        clip = self.recorder.stop(tail_ms=0)
        LOG.info("запись отменена (%d мс выброшено)", int(clip.duration_ms))
        self._beep("error")
        self._emit({"type": "latch", "value": False})
        self._emit({"type": "state", "value": "idle"})

    def on_stop(self) -> None:
        if not self._recording:
            return
        hwnd, title = insert.foreground_window()
        translate = self._rec_translate
        self._rec_translate = False
        self._recording = False
        self._level_stop_set()
        self._emit({"type": "latch", "value": False})
        clip = self.recorder.stop()
        self._stop_ts = time.monotonic()
        if self._discard:
            self._emit({"type": "state", "value": "idle"})
            return
        if clip.duration_ms < self.min_ms:
            LOG.info("слишком коротко (%d мс) — пропуск", int(clip.duration_ms))
            self._emit({"type": "state", "value": "idle"})
            return
        if clip.peak < 0.002:
            LOG.warning("тишина в микрофоне — проверьте устройство %s", clip.sample_rate)
            self._beep("error")
            self._emit({"type": "state", "value": "error", "detail": "тишина в микрофоне"})
            return
        self._beep("stop")
        try:
            self.queue.put_nowait((clip, hwnd, title, translate))
        except queue.Full:
            LOG.warning("очередь переполнена — фрагмент выброшен")
            self._emit({"type": "state", "value": "error", "detail": "очередь переполнена"})

    # --- обработка --------------------------------------------------------

    def _work_loop(self) -> None:
        while True:
            clip, hwnd, title, translate = self.queue.get()
            try:
                self.process_clip(clip, title, hwnd=hwnd, translate=translate)
            except Exception:  # noqa: BLE001
                LOG.exception("сбой обработки")
                self._beep("error")
                self._emit({"type": "state", "value": "error", "detail": "сбой обработки"})
            finally:
                self.queue.task_done()

    def process_clip(self, clip: audio.Clip, title: str = "", *, hwnd: int | None = None,
                     translate: bool = False) -> str:
        t0 = time.perf_counter()
        self._emit({"type": "state", "value": "processing"})
        samples = audio.for_asr(clip)
        if len(samples) < 160:
            LOG.info("после обрезки пусто — пропуск")
            self._emit({"type": "state", "value": "idle"})
            return ""
        audio_ms = round(len(samples) / audio.TARGET_SR * 1000)
        tr = self._transcribe(samples)
        if not tr.text.strip():
            LOG.warning("распознано пусто (%.1f с записи, rms %.1f дБ)", audio_ms / 1000, audio.rms_db(samples))
            self._beep("error")
            self._emit({"type": "state", "value": "error", "detail": "речь не распознана"})
            return ""

        process_name = insert.process_name(hwnd) if hwnd else ""
        app, style = style_for(self.cfg, title, process_name)
        target = str((self.cfg.get("translate") or {}).get("target") or "en")
        res = pipeline.process_utterance(
            tr.text, self.cfg, app=app or None, style=style or None,
            translate=translate, target=target,
        )
        total = time.perf_counter() - t0

        if self.dry:
            print(f"[{res.level}] {res.text}" if res.action != "delete_previous"
                  else "[команда] удалить последнее слово")
            self._emit({"type": "state", "value": "done", "detail": f"{total:.1f} с"})
            return res.text

        if res.action == "delete_previous":
            self._delete_previous_word(hwnd)
            return ""
        if not res.text:
            # Команда могла убрать весь текст — вставлять нечего.
            LOG.info("после команд нечего вставлять")
            self._emit({"type": "state", "value": "idle"})
            return ""
        self._deliver(res.text, hwnd, tr, res, audio_ms, total, clip=clip, title=title)
        return res.text

    def _transcribe(self, samples):  # noqa: ANN001, ANN202
        """Распознаёт; при EngineError пересоздаёт движок и пробует ещё раз.

        Повтор ровно один: вторая ошибка уходит наверх, запись не зацикливается.
        Движок читается один раз: смена модели между двумя обращениями иначе
        дала бы гонку (одним движком распознаём, а чинили бы другой).
        """
        with self._engine_lock:
            engine, gen = self.engine, self._engine_gen
        try:
            return engine.transcribe(samples, audio.TARGET_SR)
        except EngineError as e:
            LOG.warning("движок %s сломался посреди работы (%s), пересоздаю и повторяю один раз",
                        getattr(engine, "name", "?"), e)
        engine = self._recover_engine(engine, gen)
        return engine.transcribe(samples, audio.TARGET_SR)

    def _recover_engine(self, engine=None, gen: int | None = None):  # noqa: ANN001, ANN202
        """Чинит сломавшийся движок и возвращает тот, которым надо повторить.

        Если пока шло распознавание движок успели сменить (поколение выросло),
        ничего не трогаем и отдаём актуальный: чинить уже нечего, а запись
        старого результата поверх нового откатила бы выбор пользователя.
        """
        with self._engine_lock:
            if engine is None:
                engine, gen = self.engine, self._engine_gen
            if gen is not None and gen != self._engine_gen:
                return self.engine
            if isinstance(engine, AutoEngine):
                engine.recover()  # следующий по цепочке
                return engine
            old = engine
            self.engine = build_engine(self.cfg)  # явный выбор: тот же движок, но чистый
            self._engine_gen += 1
            new = self.engine
        unload_engine(old)
        return new

    def _deliver(self, text: str, hwnd: int | None, tr, res, audio_ms: int, total: float,  # noqa: ANN001
                 *, clip: audio.Clip | None = None, title: str = "") -> None:
        ui = self.cfg.get("ui", {})
        hwnd_now, _ = insert.foreground_window()
        if hwnd is not None and hwnd_now != hwnd:
            # Окно сменилось, пока шла обработка: вставлять вслепую нельзя.
            insert.set_clipboard_text(text)
            self._remember(clip, tr, text, inserted=False, audio_ms=audio_ms,
                           total=total, title=title)
            LOG.warning("окно сменилось, текст в буфере обмена")
            self._beep("error")
            self._emit({"type": "state", "value": "error", "detail": "окно сменилось"})
            return
        ok = insert.insert_text(
            text,
            mode=ui.get("insert_mode", "auto"),
            paste_delay_ms=int(ui.get("paste_delay_ms", 150)),
            trailing_space=bool(ui.get("trailing_space", True)) and not text.endswith("\n"),
            keep_newlines=bool(res.commands),
        )
        LOG.info(
            "%.1f с записи | распознано %.2f с | итого %.2f с | %s | %s",
            audio_ms / 1000, tr.ms / 1000, total, res.level, "вставлено" if ok else "НЕ вставлено",
        )
        LOG.debug("сырое: %s", tr.text)
        LOG.debug("готовое: %s", text)
        if not ok:
            insert.set_clipboard_text(text)
            self._remember(clip, tr, text, inserted=False, audio_ms=audio_ms,
                           total=total, title=title)
            self._beep("error")
            self._emit({"type": "state", "value": "error", "detail": "не вставлено, текст в буфере"})
            return
        self._last_insert = {
            "hwnd": hwnd,
            "content": text + (" " if (ui.get("trailing_space", True) and not text.endswith("\n")) else ""),
            "ts": time.monotonic(),
        }
        self._remember(clip, tr, text, inserted=True, audio_ms=audio_ms,
                       total=total, title=title)
        self._emit({"type": "state", "value": "done", "detail": f"{total:.1f} с"})

    def _delete_previous_word(self, hwnd: int | None) -> bool:
        """Команда «удали последнее слово»: стирает слово из прошлой вставки."""
        last = self._last_insert
        reason = ""
        if last is None or hwnd is None or last.get("hwnd") != hwnd:
            reason = "прошлая вставка была в другом окне или её не было"
        elif time.monotonic() - float(last.get("ts") or 0.0) > LAST_INSERT_TTL_S:
            reason = "прошлая вставка была слишком давно"
        if reason:
            LOG.warning("удалять нечего: %s", reason)
            self._beep("error")
            self._emit({"type": "state", "value": "error", "detail": "удалять нечего"})
            return False
        content = str(last.get("content") or "")
        count = _erase_count(content)
        if count <= 0:
            LOG.warning("удалять нечего: в прошлой вставке нет слов")
            self._beep("error")
            self._emit({"type": "state", "value": "error", "detail": "удалять нечего"})
            return False
        ok = insert.send_backspaces(count)
        if ok:
            self._last_insert = {"hwnd": hwnd, "content": content[:-count],
                                 "ts": time.monotonic()}
            LOG.info("удалено последнее слово (%d символов Backspace)", count)
            self._emit({"type": "state", "value": "done", "detail": "слово удалено"})
        else:
            LOG.warning("не удалось стереть слово: Backspace не прошёл")
            self._beep("error")
            self._emit({"type": "state", "value": "error", "detail": "не удалось удалить"})
        return ok

    def _remember(self, clip, tr, text: str, *, inserted: bool, audio_ms: int,  # noqa: ANN001
                  total: float, title: str = "") -> None:
        """Кладёт диктовку в историю. Ошибка истории не должна ломать вставку."""
        if self.history is None:
            return
        try:
            self.history.add(
                raw=tr.text,
                text=text,
                app=title,
                engine=getattr(tr, "engine", "") or getattr(self.engine, "name", ""),
                audio_ms=audio_ms,
                total_ms=total,
                inserted=inserted,
                samples=clip.samples if clip is not None else None,
                sample_rate=clip.sample_rate if clip is not None else audio.TARGET_SR,
            )
        except Exception as e:  # noqa: BLE001 - журнал важнее истории
            LOG.warning("история не записана: %s", e)

    def retry_history(self, entry_id: str, engine_name: str | None = None) -> dict:
        """Распознаёт сохранённую запись заново, другим движком.

        Возвращает {'text', 'raw', 'engine'} или {'error': причина}. Модель
        создаётся отдельно и выгружается сразу: история не должна подменять
        основной движок демона.
        """
        if self.history is None:
            return {"error": "история выключена"}
        wav = self.history.audio(entry_id)
        entry = self.history.get(entry_id)
        if entry is None or wav is None:
            return {"error": "запись истории не найдена"}
        cfg = copy.deepcopy(self.cfg)
        if engine_name in ("gigaam", "whisper"):
            cfg.setdefault("stt", {})["engine"] = engine_name
        engine = build_engine(cfg)
        try:
            samples, sr = audio.load_wav(wav)
            prepared = audio.for_asr(audio.Clip(samples=samples, sample_rate=sr))
            tr = engine.transcribe(prepared, audio.TARGET_SR)
            if not tr.text.strip():
                return {"error": "речь не распознана"}
            res = pipeline.process(tr.text, self.cfg, app=entry.get("app") or None)
            return {"text": res.text, "raw": tr.text, "engine": tr.engine}
        except Exception as e:  # noqa: BLE001 - пользователю нужна причина, а не трейс
            LOG.warning("повтор из истории не удался: %s", e)
            return {"error": f"{type(e).__name__}: {e}"}
        finally:
            unload_engine(engine)


# --- отдельные режимы для проверки ---------------------------------------

def record_once(seconds: float, *, dry: bool = True) -> str:
    cfg = cfg_mod.load()
    setup_logging()
    daemon = DictationDaemon(cfg, dry=dry)
    print(f"Говорите… запись {seconds:.1f} с")
    try:
        daemon.recorder.start()
        time.sleep(seconds)
        hwnd = None if dry else insert.foreground_window()[0]
        clip = daemon.recorder.stop(tail_ms=0)
    finally:
        daemon.recorder.close()
    print(f"записано {clip.duration_ms:.0f} мс, пик {clip.peak:.2f}")
    if not dry:
        daemon.warmup()
        time.sleep(0.1)
    return daemon.process_clip(clip, hwnd=hwnd)


def process_file(path: str, *, engine_name: str | None = None) -> None:
    cfg = cfg_mod.load()
    if engine_name:
        cfg["stt"]["engine"] = engine_name
    samples, sr = audio.load_wav(path)
    clip = audio.Clip(samples=samples, sample_rate=sr)
    prepared = audio.for_asr(clip)
    engine = build_engine(cfg)
    tr = engine.transcribe(prepared, audio.TARGET_SR)
    res = pipeline.process(tr.text, cfg)
    print(f"движок: {getattr(engine, 'describe', lambda: engine.name)()}")
    print(f"вход:    {tr.text}")
    print(f"выход:  {res.text}")
    print(f"время:  распознавание {tr.ms:.0f} мс на {tr.audio_ms:.0f} мс записи (x{tr.speed}), "
          f"чистка {res.total_ms:.0f} мс ({res.level}, LLM {res.llm_ms:.0f} мс)")
    for note in res.notes:
        print(f"  · {note}")


def show_devices() -> int:
    for dev in audio.list_input_devices():
        mark = "*" if dev["default"] else " "
        print(f"{mark} [{dev['index']:>2}] {dev['name']}  ({dev['rate']} Гц, каналов {dev['channels']})")
    return 0


def _alert(text: str, title: str = "Dictum") -> None:
    """Сообщение пользователю, когда консоли нет (оконная сборка).

    Оконный exe не показывает stderr, поэтому единственный способ что-то
    сказать — системное окно сообщения.
    """
    try:
        print(text, file=sys.stderr)
    except Exception:  # noqa: BLE001 - stderr в оконной сборке может быть None
        pass
    if not getattr(sys, "frozen", False):
        return
    try:
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x00000040)
    except Exception:  # noqa: BLE001 - сообщение не должно мешать запуску
        pass


def tray_check(seconds: float = 15.0) -> int:
    """Проверка значка в трее: печатает, приняла ли его оболочка.

    Нужна, когда «приложение не запускается»: оконная сборка при отказе
    Shell_NotifyIcon не показывает ничего, и причину иначе не увидеть.
    """
    from .ui.tray import Tray

    print("создаю значок в области уведомлений…")
    tray = Tray(lambda event: None, False, False)
    time.sleep(3.0)
    info = tray.diagnostics()
    added = info.get("added")
    if added:
        print("значок добавлен: да")
    elif added is False:
        print("значок добавлен: НЕТ")
        code = info.get("error")
        if code:
            try:
                print(f"ошибка: код {code} — {ctypes.WinError(code).strerror}")
            except Exception:  # noqa: BLE001
                print(f"ошибка: код {code}")
        print("частая причина: программа лежит в папке с мандатной меткой Low "
              "(песочница, рабочий каталог агента) — Windows не пускает такой "
              "процесс в панель задач. Скопируйте сборку в обычную папку.")
    else:
        print("значок добавлен: неизвестно (оболочка ещё не ответила)")
    print("даже добавленный значок Windows 11 прячет под стрелкой «^» справа от часов")
    if seconds > 0:
        print(f"значок будет виден ещё {seconds:.0f} с")
        time.sleep(seconds)
    tray.close()
    return 0 if added else 1


def _serve(*, dry: bool, verbose: bool, ui: bool = True) -> int:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_mutex = kernel32.CreateMutexW
    create_mutex.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    create_mutex.restype = wintypes.HANDLE
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = (wintypes.HANDLE,)
    close_handle.restype = wintypes.BOOL
    ctypes.set_last_error(0)
    mutex = create_mutex(None, False, r"Local\Dictum.DictationDaemon")
    error = ctypes.get_last_error()
    if not mutex:
        print(f"Не удалось создать мьютекс демона: {ctypes.WinError(error)}", file=sys.stderr)
        return 1
    try:
        if error == 183:
            # Уже запущен: просим работающий экземпляр показать окно настроек.
            # Если он не ответил (другая версия, завис), говорим словами.
            request = cfg_mod.config_dir() / "show-settings.request"
            try:
                request.parent.mkdir(parents=True, exist_ok=True)
                request.write_text("1", encoding="utf-8")
            except OSError:
                request = None
            if request is not None:
                for _ in range(15):
                    time.sleep(0.1)
                    if not request.exists():
                        print("Dictum уже запущен — открываю его окно настроек.", file=sys.stderr)
                        return 0
            _alert(
                "Dictum уже запущен в этом сеансе Windows.\n\n"
                "Значок приложения — в области уведомлений: на Windows 11 новые "
                "значки прячутся под стрелкой «^». Если значка нет ни там, ни на "
                "панели задач, закройте Dictum через диспетчер задач и запустите "
                "ещё раз."
            )
            return 1
        setup_logging(verbose=verbose)
        cfg = cfg_mod.load()
        # Путь к папке мог измениться: автозапуск должен вести на этот экземпляр.
        from . import autostart

        autostart.sync(cfg)
        return DictationDaemon(cfg, dry=dry).run_forever(ui=ui)
    finally:
        close_handle(mutex)


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass
    parser = argparse.ArgumentParser(prog="dictum.daemon", description="Dictum: диктовка в фоне")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("serve", help="слушать горячую клавишу")
    p.add_argument("--dry", action="store_true", help="не вставлять, только печатать результат")
    p.add_argument("--verbose", action="store_true", help="включить отладочный журнал")
    p.add_argument("--no-ui", action="store_true", help="без трея и виджета (тихий режим)")

    p = sub.add_parser("once", help="записать N секунд и показать результат")
    p.add_argument("seconds", nargs="?", type=float, default=3.0)
    p.add_argument("--insert", action="store_true", help="вставить в активное окно")

    p = sub.add_parser("file", help="прогнать WAV-файл")
    p.add_argument("path")
    p.add_argument("--engine", default=None)

    sub.add_parser("devices", help="список микрофонов")

    p = sub.add_parser("tray-check", help="проверить, добавляется ли значок в трей")
    p.add_argument("--seconds", type=float, default=15.0, help="сколько держать значок")

    args = parser.parse_args(argv)
    if args.cmd == "serve":
        return _serve(dry=args.dry, verbose=args.verbose, ui=not args.no_ui)
    if args.cmd == "tray-check":
        return tray_check(args.seconds)
    if args.cmd == "once":
        text = record_once(args.seconds, dry=not args.insert)
        print(f"итог: {text}")
        return 0 if text else 1
    if args.cmd == "file":
        setup_logging()
        process_file(args.path, engine_name=args.engine)
        return 0
    if args.cmd == "devices":
        return show_devices()
    return 2


if __name__ == "__main__":
    sys.exit(main())
