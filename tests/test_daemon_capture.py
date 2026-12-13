"""Защита от горячей клавиши и проверка микрофона в демоне — без звуковой карты."""
from __future__ import annotations

import copy
import threading
import time

import numpy as np
import pytest

from dictum import audio, daemon
from dictum import config as cfg_mod
from dictum.stt import Transcript


class FakeEngine:
    name = "fake"

    def warmup(self) -> None:
        pass

    def unload(self) -> None:
        pass

    def transcribe(self, samples, sample_rate=16000):  # noqa: ANN001, ANN201
        return Transcript(text="проверка", engine="fake")


class FakeRecorder:
    """Подмена audio.Recorder: помнит устройство и порядок вызовов."""

    instances: list["FakeRecorder"] = []

    def __init__(self, device=None, sample_rate=None, **kw):  # noqa: ANN001
        self.device = device
        self.level = 0.5
        self.started = self.closed = False
        self.calls: list[str] = []
        FakeRecorder.instances.append(self)

    def start(self) -> None:
        self.started = True
        self.calls.append("start")

    def stop(self, tail_ms: int = 0):  # noqa: ANN201
        self.calls.append("stop")
        t = np.arange(16000, dtype=np.float32) / 16000
        return audio.Clip(samples=(0.1 * np.sin(2 * np.pi * 220 * t)).astype(np.float32), sample_rate=16000)

    def close(self) -> None:
        self.closed = True
        self.calls.append("close")


@pytest.fixture
def d(monkeypatch):  # noqa: ANN001, ANN201
    FakeRecorder.instances = []
    monkeypatch.setattr(audio, "Recorder", FakeRecorder)
    monkeypatch.setattr(daemon, "build_engine", lambda cfg, **kw: FakeEngine())
    monkeypatch.setattr(daemon, "MIC_TEST_SECONDS", 0.2)
    monkeypatch.setattr(daemon.insert, "is_inserting", lambda: False)
    monkeypatch.setattr(daemon, "_beep", lambda *a, **k: None)
    cfg = copy.deepcopy(cfg_mod.DEFAULT_CONFIG)
    cfg["ui"]["input_device"] = 7
    cfg["stt"]["input_device"] = None
    return daemon.DictationDaemon(cfg)


def _noop(*a):  # noqa: ANN002, ANN202
    pass


def test_mic_test_uses_passed_device(d):  # noqa: ANN001
    d._run_mic_test(_noop, _noop, device=3)
    assert FakeRecorder.instances[-1].device == 3


def test_mic_test_none_means_system_default(d):  # noqa: ANN001
    # None — осознанный выбор «системный по умолчанию», а не «возьми сохранённый».
    d._run_mic_test(_noop, _noop, device=None)
    assert FakeRecorder.instances[-1].device is None


def test_mic_test_without_device_uses_saved(d):  # noqa: ANN001
    d._run_mic_test(_noop, _noop)
    assert FakeRecorder.instances[-1].device == 7


@pytest.mark.parametrize("backend", ["poll", "hook"])
def test_on_start_ignored_during_mic_test(d, backend):  # noqa: ANN001
    """on_start сам проверяет защиту: хук про флаг не знает (оба бэкенда зовут on_start)."""
    d.cfg["ui"]["hotkey_backend"] = backend
    seen = []

    def level(value):  # noqa: ANN001, ANN202
        if not seen:
            d.on_start()
            seen.append(d._recording)

    daemon_recorder_calls = len(FakeRecorder.instances)
    report = d._run_mic_test(level, _noop, device=1)
    assert seen == [False]
    assert d._recording is False
    assert report.error == ""
    # Кроме самой проверки никто не открывал микрофон.
    assert all(r.device == 1 for r in FakeRecorder.instances[daemon_recorder_calls:])
    assert not d._ui_capture


def test_poller_ignore_covers_capture(d):  # noqa: ANN001
    d.cfg["ui"]["hotkey_backend"] = "poll"
    _, hotkey = d._build_hotkey()
    assert not hotkey._ignore()
    d.on_capture(True)
    assert hotkey._ignore()
    d.on_capture(False)
    assert not hotkey._ignore()


def test_on_start_blocked_by_hotkey_capture(d):  # noqa: ANN001
    d.on_capture(True)
    d.on_start()
    assert d._recording is False
    d.on_capture(False)
    d.on_start()
    assert d._recording is True


def test_recording_cancelled_before_guard_is_released(d):  # noqa: ANN001
    d.on_start()
    assert d._recording
    d._run_mic_test(_noop, _noop, device=1)
    assert d._recording is False
    assert d._discard is True


def test_second_mic_test_is_rejected(d, monkeypatch):  # noqa: ANN001
    monkeypatch.setattr(daemon, "MIC_TEST_WAIT_S", 0.05)
    monkeypatch.setattr(daemon, "MIC_TEST_SECONDS", 0.5)
    inside = threading.Event()
    results = {}

    def first():  # noqa: ANN202
        results["first"] = d._run_mic_test(lambda v: inside.set(), _noop, device=1)

    t = threading.Thread(target=first)
    t.start()
    assert inside.wait(2)
    second = d._run_mic_test(_noop, _noop, device=2)
    t.join(3)
    assert "другая проверка" in second.error
    assert results["first"].error == ""
    # Вторая не трогала микрофон: был только Recorder первой проверки.
    assert [r.device for r in FakeRecorder.instances if r.started] == [1]
    assert not d._ui_capture


def test_cancel_stops_recording_and_releases_guard(d, monkeypatch):  # noqa: ANN001
    monkeypatch.setattr(daemon, "MIC_TEST_SECONDS", 5.0)
    cancel = threading.Event()
    inside = threading.Event()
    results = {}

    def work():  # noqa: ANN202
        results["r"] = d._run_mic_test(lambda v: inside.set(), _noop, device=1, cancel=cancel)

    t = threading.Thread(target=work)
    t0 = time.monotonic()
    t.start()
    assert inside.wait(2)
    assert d._ui_capture  # пока идёт запись — защита стоит
    cancel.set()  # окно закрыли
    t.join(2)
    assert not t.is_alive()
    assert time.monotonic() - t0 < 2.5  # не досиживаем все 5 секунд
    assert "отменена" in results["r"].error
    rec = [r for r in FakeRecorder.instances if r.started][0]
    assert rec.closed and "stop" not in rec.calls
    assert not d._ui_capture
    # Замок «проверка идёт» отпущен: новая проверка проходит.
    monkeypatch.setattr(daemon, "MIC_TEST_SECONDS", 0.1)
    assert d._run_mic_test(_noop, _noop, device=1).error == ""


def test_cancel_before_start_does_not_record(d):  # noqa: ANN001
    cancel = threading.Event()
    cancel.set()
    report = d._run_mic_test(_noop, _noop, device=1, cancel=cancel)
    assert "отменена" in report.error
    assert not [r for r in FakeRecorder.instances if r.started]


def test_mic_test_does_not_release_hotkey_capture(d):  # noqa: ANN001
    """Проверка завершилась, а клавишу пользователь всё ещё назначает — защита остаётся."""
    d.on_capture(True)
    d._run_mic_test(_noop, _noop, device=1)
    assert d._ui_capture
    d.on_start()
    assert d._recording is False
    d.on_capture(False)
    assert not d._ui_capture


def test_hotkey_capture_does_not_release_mic_test(d):  # noqa: ANN001
    """Окно шлёт on_capture(False) при каждом закрытии/сохранении — даже без True."""
    seen = []

    def level(value):  # noqa: ANN001, ANN202
        if not seen:
            d.on_capture(False)
            seen.append(d._ui_capture)

    d._run_mic_test(level, _noop, device=1)
    assert seen == [True]
    assert not d._ui_capture


def test_repeated_capture_true_does_not_accumulate(d):  # noqa: ANN001
    d.on_capture(True)
    d.on_capture(True)
    d.on_capture(False)
    assert not d._ui_capture


# --- окно проверки ---------------------------------------------------------

def _tk_or_skip():  # noqa: ANN202
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("нет дисплея для Tk")
    root.withdraw()
    return root


def test_dialog_passes_device_and_close_cancels(d):  # noqa: ANN001
    from dictum.ui import theme as T
    from dictum.ui.mictest import MicTestDialog

    root = _tk_or_skip()
    try:
        theme = T.Theme(root) if hasattr(T, "Theme") else None
        if theme is None:
            pytest.skip("тема недоступна")
        got = {}
        started = threading.Event()
        done = threading.Event()

        def runner(on_level, on_phase, device=None, cancel=None):  # noqa: ANN001, ANN202
            got["device"], got["cancel"] = device, cancel
            started.set()
            cancel.wait(3)
            done.set()
            return daemon.mictest.MicReport(seconds=0, sample_rate=0, level_db=-120, peak_db=-120, error="x")

        dlg = MicTestDialog(root, theme, runner, "Гарнитура", device=5)
        assert started.wait(2)
        assert got["device"] == 5
        assert not got["cancel"].is_set()
        dlg.close()
        assert got["cancel"].is_set()
        assert done.wait(2)
    finally:
        root.destroy()

def test_mic_test_explains_rejected_device(d, monkeypatch):  # noqa: ANN001
    """Отказ PortAudio превращается в понятную фразу, а не в текст библиотеки."""
    class BusyRecorder(FakeRecorder):
        def start(self) -> None:
            raise OSError("Error opening InputStream: Device unavailable [-9985]")

    monkeypatch.setattr(audio, "Recorder", BusyRecorder)
    report = d._run_mic_test(_noop, _noop, device=1)
    assert report.verdict == "error"
    assert "занят" in report.error.lower()
    assert "OSError" not in report.error
