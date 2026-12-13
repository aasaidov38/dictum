"""Очередь событий между демоном Dictum и главным потоком Tk."""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from queue import Empty, Queue
from threading import Event

__all__ = ["UiActions", "UiBridge"]

LOG = logging.getLogger(__name__)

# События демона про обновление: проверка, прогресс загрузки, готовность, сбой.
UPDATE_EVENTS = frozenset({"update", "update-progress", "update-ready", "update-error"})


def _noop(*args):
    pass


@dataclass
class UiActions:
    on_quit: Callable[[], None] = _noop
    on_save: Callable[[dict], None] = _noop
    on_capture: Callable[[bool], None] = _noop
    # Проверка микрофона: (on_level, on_phase, device=..., cancel=...) -> MicReport.
    # Живёт в демоне, потому что там уже открыт движок и освобождён микрофон.
    # device — микрофон, выбранный в окне (None = системный по умолчанию; не
    # передан — сохранённый); cancel — threading.Event: закрытие окна просит
    # прервать запись.
    run_mic_test: Callable[..., object] | None = None
    # Обновления (живут в демоне, окно зовёт их из фоновых потоков):
    # check_updates() -> dict; install_update(on_progress=None) -> Applied;
    # restart_for_update(applied=None) -> bool. None — раздел «Обновления» скрыт.
    check_updates: Callable[..., object] | None = None
    install_update: Callable[..., object] | None = None
    restart_for_update: Callable[..., object] | None = None
    # История: retry(entry_id, engine) -> {"text", "raw", "engine"} | {"error"}.
    # None — пункт «История» в трее скрыт.
    history_retry: Callable[..., dict] | None = None
    # Веса скачались: демон может пересоздать движок и прогреть его.
    models_ready: Callable[[], None] | None = None


def _request_path():
    """Файл-просьба открыть настройки: так второй запуск будит первый.

    Отдельный файл проще любого межпроцессного канала: экземпляр всё равно
    просыпается каждые 30 мс, чтобы разобрать очередь событий.
    """
    from .. import config as cfg_mod

    return cfg_mod.config_dir() / "show-settings.request"


class UiBridge:
    def __init__(self, cfg: dict, actions: UiActions | None = None) -> None:
        self.cfg = cfg
        self.actions = actions if actions is not None else UiActions()
        self._events = Queue()
        self._stop_requested = Event()
        self._root = self._overlay = self._settings = self._tray = self._history = None
        self._models = None
        self._drain_job = None
        self._recording = self._latched = False
        self._tray_failed = False
        # Последние итоговые события обновления: окно могло быть закрыто, когда
        # фоновая проверка закончилась, — новое окно получит их при открытии.
        self._update_events: dict[str, dict] = {}

    def post(self, event: dict) -> None:
        self._events.put_nowait(event)

    def stop(self) -> None:
        self._stop_requested.set()

    def start(self) -> None:
        import tkinter as tk

        from .dpi import enable_dpi_awareness

        ui = self.cfg.get("ui", {})
        if self._stop_requested.is_set() or not (ui.get("tray", True) or ui.get("overlay", True)):
            return
        enable_dpi_awareness()  # строго до создания tk.Tk()
        root = self._root = tk.Tk()
        try:
            root.withdraw()
            self._apply_config(self.cfg)
            if not self._models_present():
                # Первый запуск тонкого установщика: без весов диктовка не
                # работает, поэтому сначала окно загрузки моделей.
                self._open_models()
            elif self._tray is None:
                self._open_settings()
            elif not ui.get("welcomed"):
                # Первый запуск: значок мог уехать под «^» в Windows 11, и тогда
                # приложение выглядит незапустившимся — показываем окно сами.
                self._open_settings()
                self._mark_welcomed()
            self._drain_job = root.after(30, self._drain)
            root.mainloop()
        finally:
            try:
                if self._tray is not None:
                    self._tray.close()
                if self._settings is not None:
                    self._settings.close()
                if self._history is not None:
                    self._history.close()
                if self._models is not None:
                    self._models.close()
                if self._overlay is not None:
                    self._overlay.close()
            finally:
                if self._drain_job is not None:
                    root.after_cancel(self._drain_job)
                root.destroy()
                self._root = self._overlay = self._settings = self._tray = self._history = None
                self._models = None
                self._drain_job = None

    def _drain(self):
        self._drain_job = None
        try:
            for _ in range(256):
                if self._stop_requested.is_set():
                    break
                try:
                    event = self._events.get_nowait()
                except Empty:
                    break
                self._dispatch(event)
            self._check_request()
        finally:
            if self._stop_requested.is_set():
                # after вызывается здесь: даже планирование Tk остаётся в главном потоке.
                self._root.after(0, self._root.quit)
            else:
                self._drain_job = self._root.after(30, self._drain)

    def _dispatch(self, event):
        kind = event.get("type")
        if kind == "quit":
            self.stop()
        elif kind == "config":
            self._apply_config(event["cfg"])
        elif kind == "_tray":
            self._tray_command(event["value"])
        elif kind == "tray_failed":
            # Значка нет — единственный способ не оставить пользователя
            # с пустым экраном: показать окно настроек.
            LOG.warning("значок трея недоступен, открываю окно настроек")
            self._tray_failed = True
            self._open_settings()
        elif kind in UPDATE_EVENTS:
            self._update_event(event)
        elif kind == "state":
            state = event["value"]
            if state not in ("idle", "listening", "processing", "done", "error"):
                return
            self._recording = state == "listening"
            if state == "idle":
                self._latched = False
            if self._tray is not None:
                self._tray.set_recording(self._recording)
            if self._overlay is not None:
                self._overlay.show(state, event.get("detail"), event.get("ttl", 2.5))
        elif kind == "latch":
            self._latched = event["value"]
            if self._overlay is not None:
                self._overlay.set_latch(self._latched)
        elif self._overlay is not None:
            if kind == "level":
                self._overlay.set_level(event["value"])
            elif kind == "message":
                self._overlay.show("message", event["text"], event.get("ttl", 2.5),
                                   event.get("kind", "info"))

    def _apply_config(self, cfg):
        self.cfg = cfg
        if self._settings is not None:
            self._settings.cfg = cfg
        ui = cfg.get("ui", {})
        size = ui.get("widget_size", "compact")
        if ui.get("overlay", True):
            if self._overlay is None:
                self._overlay = self._new_overlay(size)
            elif self._overlay.size != size:
                # Размер меняется только пересозданием: элементы канвы уже нарисованы.
                self._overlay.close()
                self._overlay = self._new_overlay(size)
        elif self._overlay is not None:
            self._overlay.close()
            self._overlay = None
        if ui.get("tray", True):
            if self._tray is None:
                from .tray import Tray

                self._tray = Tray(self.post, self.actions.run_mic_test is not None, self._recording,
                                  can_update=self.actions.check_updates is not None,
                                  can_history=self.actions.history_retry is not None,
                                  can_models=not self._models_present())
        elif self._tray is not None:
            self._tray.close()
            self._tray = None

    def _new_overlay(self, size):
        from .overlay import Overlay

        overlay = Overlay(self._root, size=size)
        if self._recording:
            overlay.set_latch(self._latched)
            overlay.show("listening")
        return overlay

    def _update_event(self, event):
        """Событие обновления: запоминаем итог и передаём открытому окну."""
        kind = event["type"]
        if kind == "update":
            # Новая проверка отменяет старые «готово»/«ошибка» только если версия иная.
            self._update_events["update"] = event
            self._update_events.pop("update-error", None)
        elif kind in ("update-ready", "update-error"):
            self._update_events[kind] = event
            if kind == "update-ready":
                self._update_events.pop("update-error", None)
        if self._settings is not None:
            try:
                self._settings.on_update_event(event)
            except Exception:  # noqa: BLE001 - окно не должно ронять разбор очереди
                LOG.exception("событие обновления не показано")

    def _open_settings(self, mic_test: bool = False, updates: bool = False):
        if self._settings is None:
            from .settings import Settings

            self._settings = Settings(self._root, self.cfg, self.actions, self._settings_closed,
                                      quit_label=self._tray_failed)
            for kind in ("update", "update-ready", "update-error"):
                if kind in self._update_events:
                    self._settings.on_update_event(self._update_events[kind])
            if self._tray_failed:
                self._settings.hint.configure(
                    text="Значок в трей поставить не удалось, поэтому меню у часов нет.\n"
                         "Окно можно открыть снова, запустив dictum.exe ещё раз;\n"
                         "выход — кнопкой «Выход».")
        else:
            self._settings.window.deiconify()
            self._settings.window.lift()
        if mic_test and self._settings is not None:
            # Из трея: сразу проверка микрофона, а не просто настройки.
            self._settings.open_mic_test()
        if updates and self._settings is not None:
            # Из трея: показываем раздел обновлений и сразу проверяем.
            self._settings.open_updates()

    def _check_request(self):
        """Второй запуск просит показать настройки — открываем и убираем просьбу."""
        path = _request_path()
        try:
            if not path.exists():
                return
            path.unlink()
        except OSError as e:  # noqa: BLE001 - просьба не должна ломать интерфейс
            LOG.debug("просьба показать настройки не прочитана: %s", e)
            return
        self._open_settings()

    def _mark_welcomed(self):
        """Запоминает, что окно первого запуска уже показано."""
        ui = self.cfg.setdefault("ui", {})
        if ui.get("welcomed"):
            return
        ui["welcomed"] = True
        try:
            from .. import config as cfg_mod

            cfg_mod.save(self.cfg)
        except OSError as e:  # noqa: BLE001 - без отметки просто покажем окно ещё раз
            LOG.debug("отметка первого запуска не сохранена: %s", e)

    def _settings_closed(self):
        self._settings = None

    def _open_history(self):
        """История диктовок — отдельным окном, без настроек."""
        if self._history is not None:
            try:
                self._history.window.deiconify()
                self._history.window.lift()
                return
            except tk.TclError:
                self._history = None
        from .history import HistoryDialog

        self._history = HistoryDialog(
            self._root, self._theme(), self.actions.history_retry,
            on_close=self._history_closed, cfg=self.cfg,
        )

    def _history_closed(self):
        self._history = None

    def _models_present(self) -> bool:
        try:
            from .. import models

            return models.has_models()
        except Exception:  # noqa: BLE001 - без проверки считаем, что веса есть
            return True

    def _open_models(self):
        """Окно загрузки весов: первый запуск или пункт из трея."""
        if self._models is not None:
            try:
                self._models.window.deiconify()
                self._models.window.lift()
                return
            except tk.TclError:
                self._models = None
        from .models import ModelsDialog

        self._models = ModelsDialog(
            self._root, self._theme(), self.cfg,
            on_close=self._models_closed, on_ready=self.actions.models_ready,
        )

    def _models_closed(self):
        self._models = None

    def _theme(self):
        """Тема для окон, открываемых без настроек."""
        from . import theme as T

        return T.Theme(self._root)

    def _tray_command(self, command):
        if command == "settings":
            self._open_settings()
        elif command == "history":
            self._open_history()
        elif command == "models":
            self._open_models()
        elif command == "test_mic" and self.actions.run_mic_test is not None:
            self._open_settings(mic_test=True)
        elif command == "updates" and self.actions.check_updates is not None:
            self._open_settings(updates=True)
        elif command == "quit":
            self.actions.on_quit()
        elif command == "log":
            import os
            from pathlib import Path

            folder = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "dictum"
            log = folder / "dictum.log"
            try:
                os.startfile(log if log.is_file() else folder)
            except OSError:
                self._dispatch({"type": "message", "text": "Журнал недоступен", "kind": "error"})
