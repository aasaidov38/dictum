"""Обновления в интерфейсе: проверка при старте, установка, перезапуск, окно.

Сеть и установка подменены: проверяется только склейка демона и окна с update.py.
"""
from __future__ import annotations

import copy
import time
from datetime import datetime, timedelta, timezone

import pytest

from dictum import audio, daemon, update
from dictum import config as cfg_mod
from dictum.stt import Transcript


class FakeEngine:
    name = "fake"

    def warmup(self) -> None:
        pass

    def unload(self) -> None:
        pass

    def transcribe(self, samples, sample_rate=16000):  # noqa: ANN001, ANN201
        return Transcript(text="x", engine="fake")


class FakeUi:
    """Подделка UiBridge: просто копит события."""

    def __init__(self) -> None:
        self.events: list[dict] = []

    def post(self, event: dict) -> None:
        self.events.append(event)

    def kinds(self) -> list[str]:
        return [e["type"] for e in self.events]


def _info(available: bool = True, **kw) -> update.UpdateInfo:  # noqa: ANN003
    comp = update.Component("app", "id-1", "http://x/app.zip", "ab", 5_000_000, 3)
    return update.UpdateInfo(
        available=available, current="0.1.0", remote="9.9.9" if available else "0.1.0",
        notes="Исправления", components={"app": comp} if available else {}, **kw,
    )


@pytest.fixture
def state(monkeypatch, tmp_path):  # noqa: ANN001, ANN201
    """Служебный JSON в памяти: тест не пишет в настоящий каталог настроек."""
    box: dict = {}
    monkeypatch.setattr(update, "load_state", lambda: copy.deepcopy(box))
    monkeypatch.setattr(update, "save_state", lambda s: (box.clear(), box.update(copy.deepcopy(s))))
    monkeypatch.setattr(update, "app_dir", lambda: tmp_path)
    return box


@pytest.fixture
def d(monkeypatch, state):  # noqa: ANN001, ANN201
    monkeypatch.setattr(audio, "Recorder", lambda *a, **k: None)
    monkeypatch.setattr(daemon, "build_engine", lambda cfg, **kw: FakeEngine())
    monkeypatch.setattr(update, "is_frozen", lambda: True)
    cfg = copy.deepcopy(cfg_mod.DEFAULT_CONFIG)
    svc = daemon.DictationDaemon(cfg)
    svc.ui = FakeUi()
    return svc


def _stamp(**delta) -> str:  # noqa: ANN003
    return (datetime.now(timezone.utc) - timedelta(**delta)).isoformat(timespec="seconds")


# --- проверка при старте ---------------------------------------------------


def test_start_check_runs_when_last_check_is_old(d, state, monkeypatch):  # noqa: ANN001
    state["last_check"] = _stamp(hours=30)
    monkeypatch.setattr(update, "check", lambda cfg=None, **kw: _info())
    thread = d.check_updates_on_start()
    assert thread is not None
    thread.join(5)
    event = next(e for e in d.ui.events if e["type"] == "update")
    info = event["info"]
    assert info["available"] and info["version"] == "9.9.9"
    assert info["bytes"] == 5_000_000
    assert info["needs_installer"] is False and info["error"] == ""
    assert "models_changed" in info and info["notes"] == "Исправления"
    # метка обновилась — следующая проверка не раньше чем через сутки
    assert datetime.fromisoformat(state["last_check"]) > datetime.now(timezone.utc) - timedelta(minutes=1)


def test_start_check_runs_without_any_mark(d, monkeypatch):  # noqa: ANN001
    monkeypatch.setattr(update, "check", lambda cfg=None, **kw: _info(available=False))
    thread = d.check_updates_on_start()
    assert thread is not None
    thread.join(5)
    assert d.ui.kinds() == ["update"]


def test_start_check_skipped_same_day(d, state, monkeypatch):  # noqa: ANN001
    state["last_check"] = _stamp(hours=2)
    calls: list[int] = []
    monkeypatch.setattr(update, "check", lambda *a, **k: calls.append(1) or _info())
    assert d.check_updates_on_start() is None
    time.sleep(0.05)
    assert calls == [] and d.ui.events == []


def test_start_check_disabled_by_config(d, state, monkeypatch):  # noqa: ANN001
    d.cfg["update"]["check_on_start"] = False
    calls: list[int] = []
    monkeypatch.setattr(update, "check", lambda *a, **k: calls.append(1) or _info())
    assert d.check_updates_on_start() is None
    assert calls == []


def test_start_check_skipped_from_sources(d, monkeypatch):  # noqa: ANN001
    monkeypatch.setattr(update, "is_frozen", lambda: False)
    calls: list[int] = []
    monkeypatch.setattr(update, "check", lambda *a, **k: calls.append(1) or _info())
    assert d.check_updates_on_start() is None
    assert calls == []


def test_failed_check_does_not_set_last_check(d, state, monkeypatch):  # noqa: ANN001
    monkeypatch.setattr(update, "check", lambda cfg=None, **kw: _info(available=False, error="нет связи"))
    result = d.check_updates()
    assert result["error"] == "нет связи"
    assert "last_check" not in state  # офлайн-старт не отключает следующую попытку


def test_check_updates_never_raises(d, monkeypatch):  # noqa: ANN001
    def boom(*a, **k):  # noqa: ANN002, ANN003, ANN202
        raise RuntimeError("странный сбой")

    monkeypatch.setattr(update, "check", boom)
    result = d.check_updates()
    assert "странный сбой" in result["error"] and result["available"] is False
    assert d.ui.kinds() == ["update"]


# --- установка и перезапуск --------------------------------------------------


def _applied(tmp_path) -> update.Applied:  # noqa: ANN001
    return update.Applied(version="9.9.9", base=tmp_path, script=tmp_path / "install.ps1",
                          files=["dictum.exe", "_internal/a.dll"], log=tmp_path / "install.log")


def test_install_update_reports_progress_and_ready(d, monkeypatch, tmp_path):  # noqa: ANN001
    tree = tmp_path / "tree" / "_internal"
    tree.mkdir(parents=True)
    (tmp_path / "tree" / "dictum.exe").write_bytes(b"x" * 10)
    (tree / "a.dll").write_bytes(b"y" * 5)

    def fake_update_now(cfg, *, on_progress=None, **kw):  # noqa: ANN001, ANN003, ANN202
        on_progress("download", 50, 100)
        on_progress("unpack", 100, 100)
        return _applied(tmp_path)

    monkeypatch.setattr(update, "update_now", fake_update_now)
    seen: list[tuple] = []
    applied = d.install_update(lambda *a: seen.append(a))
    assert applied.version == "9.9.9"
    assert seen == [("download", 50, 100), ("unpack", 100, 100)]
    assert d.ui.kinds() == ["update-progress", "update-progress", "update-ready"]
    assert d.ui.events[0] == {"type": "update-progress", "phase": "download", "done": 50, "total": 100}
    ready = d.ui.events[-1]
    assert ready["version"] == "9.9.9" and ready["files"] == 2
    assert ready["bytes"] == 15 and ready["log"].endswith("install.log")


def test_install_update_error_becomes_status_event(d, monkeypatch):  # noqa: ANN001
    def fail(cfg, **kw):  # noqa: ANN001, ANN003, ANN202
        raise update.UpdateError("скачанный файл повреждён")

    monkeypatch.setattr(update, "update_now", fail)
    with pytest.raises(update.UpdateError):
        d.install_update()
    assert d.ui.events == [{"type": "update-error", "message": "скачанный файл повреждён"}]
    # замок отпущен: повторная попытка возможна
    assert d._update_lock.acquire(blocking=False)
    d._update_lock.release()


def test_install_update_unexpected_error_is_wrapped(d, monkeypatch):  # noqa: ANN001
    def fail(cfg, **kw):  # noqa: ANN001, ANN003, ANN202
        raise ValueError("внезапно")

    monkeypatch.setattr(update, "update_now", fail)
    with pytest.raises(update.UpdateError):
        d.install_update()
    assert "внезапно" in d.ui.events[-1]["message"]


def test_install_update_refuses_from_sources_before_download(d, monkeypatch):  # noqa: ANN001
    monkeypatch.setattr(update, "is_frozen", lambda: False)
    monkeypatch.setattr(update, "update_now", lambda *a, **k: pytest.fail("скачивать нельзя"))
    with pytest.raises(update.UpdateError, match="исходник"):
        d.install_update()
    assert d.ui.events[-1]["type"] == "update-error"


def test_restart_runs_installer_then_quits(d, monkeypatch, tmp_path):  # noqa: ANN001
    order: list[str] = []
    applied = _applied(tmp_path)
    monkeypatch.setattr(update, "run_installer", lambda a: order.append(f"installer:{a.version}"))
    d._quit_cb = lambda: order.append("quit")
    assert d.restart_for_update(applied) is True
    assert order == ["installer:9.9.9", "quit"]  # сценарий первым: он ждёт выхода


def test_restart_uses_prepared_update_and_survives_installer_error(d, monkeypatch, tmp_path):  # noqa: ANN001
    order: list[str] = []
    d._quit_cb = lambda: order.append("quit")
    d._applied = _applied(tmp_path)

    def broken(applied):  # noqa: ANN001, ANN202
        raise update.UpdateError("не нашёл PowerShell")

    monkeypatch.setattr(update, "run_installer", broken)
    assert d.restart_for_update() is False
    assert order == []  # без сценария выходить нельзя: пользователь остался бы без программы
    assert d.ui.events[-1] == {"type": "update-error", "message": "не нашёл PowerShell"}


def test_restart_without_prepared_update(d):  # noqa: ANN001
    d._quit_cb = lambda: pytest.fail("выходить не из-за чего")
    assert d.restart_for_update() is False
    assert d.ui.events[-1]["type"] == "update-error"


# --- тексты окна (без Tk) ----------------------------------------------------


def test_status_texts():  # noqa: ANN201
    from dictum.ui.settings import progress_text, update_notes, update_status

    assert update_status({"available": False}) == "Новых версий нет"
    assert update_status({"available": False, "error": "нет связи"}) == "нет связи"
    text = update_status({"available": True, "version": "1.2.3", "bytes": 70 * 1024 * 1024})
    assert "1.2.3" in text and "70,0 МБ" in text
    assert "установщик" in update_status({"available": True, "version": "2", "needs_installer": True})
    assert progress_text("download", 1024 * 1024, 2 * 1024 * 1024) == "Скачано 1,0 МБ из 2,0 МБ"
    assert progress_text("unpack", 1, 1) == "Распаковываю…"
    assert update_notes({"notes": "a", "note": "b"}) == "a\nb"
    assert len(update_notes({"notes": "я" * 5000})) <= 601


def test_ui_actions_defaults_are_safe():  # noqa: ANN201
    from dictum.ui import UiActions

    actions = UiActions()
    assert actions.check_updates is None
    assert actions.install_update is None and actions.restart_for_update is None


# --- окно (нужен дисплей) ----------------------------------------------------


def _tk_or_skip():  # noqa: ANN202
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("нет дисплея для Tk")
    root.withdraw()
    return root


def test_settings_window_follows_update_events(monkeypatch):  # noqa: ANN001
    from dictum.ui import UiActions
    from dictum.ui.settings import Settings

    root = _tk_or_skip()
    try:
        monkeypatch.setattr(audio, "list_input_devices", lambda: [])
        opened: list[str] = []
        monkeypatch.setattr("webbrowser.open", lambda url: opened.append(url))
        checks: list[int] = []
        actions = UiActions(check_updates=lambda: checks.append(1),
                            install_update=lambda: None, restart_for_update=lambda: None)
        win = Settings(root, copy.deepcopy(cfg_mod.DEFAULT_CONFIG), actions, lambda: None)
        try:
            win.on_update_event({"type": "update", "info": {
                "available": True, "version": "9.9.9", "bytes": 1024 * 1024, "can_install": True,
                "needs_installer": False, "notes": "Заметка", "installer_url": "http://i"}})
            assert "9.9.9" in win._upd_status.cget("text")
            assert win._upd_install_btn.winfo_manager() and not win._upd_dl_btn.winfo_manager()
            win.on_update_event({"type": "update-progress", "phase": "download", "done": 1, "total": 2})
            assert win._upd_busy == "install" and not win._upd_check_btn.enabled
            win.on_update_event({"type": "update-error", "message": "сеть пропала"})
            assert win._upd_status.cget("text") == "сеть пропала"
            assert win._upd_check_btn.enabled and win._upd_install_btn.enabled
            win.on_update_event({"type": "update-ready", "version": "9.9.9", "files": 1,
                                 "bytes": 1, "log": ""})
            assert win._upd_ready and win._upd_ready_row.winfo_manager()
            win.on_update_event({"type": "update", "info": {
                "available": True, "version": "10", "needs_installer": True, "installer_url": "http://i"}})
            win._upd_ready = False
            win._upd_refresh()
            assert win._upd_dl_btn.winfo_manager() and not win._upd_install_btn.winfo_manager()
            win._upd_download_page()
            assert opened == ["http://i"]
        finally:
            win.window.destroy()
    finally:
        root.destroy()
