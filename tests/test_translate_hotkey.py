"""Клавиша перевода и обработка команд в демоне."""
from __future__ import annotations

import copy

import numpy as np
import pytest

from dictum import audio, daemon, pipeline
from dictum import config as cfg_mod
from dictum.stt import Transcript


class StubEngine:
    name = "stub"

    def warmup(self) -> None:
        pass

    def transcribe(self, samples, sample_rate=16000):
        return Transcript(text="привет", engine="stub", audio_ms=500)


def _cfg() -> dict:
    cfg = copy.deepcopy(cfg_mod.DEFAULT_CONFIG)
    cfg["cleanup"]["enabled"] = False
    return cfg


@pytest.fixture
def service(monkeypatch):
    monkeypatch.setattr(daemon, "build_engine", lambda cfg: StubEngine())
    return daemon.DictationDaemon(_cfg(), dry=True)


def _clip():
    t = np.arange(8000) / 16000
    return audio.Clip((0.2 * np.sin(2 * np.pi * 500 * t)).astype(np.float32), 16000)


def test_translate_hotkey_off_by_default(service):
    main, _ = service._build_hotkey()
    spec, listener = service._build_translate_hotkey(main)
    assert spec is None and listener is None


def test_translate_hotkey_built_when_enabled(service):
    service.cfg["translate"]["enabled"] = True
    main, _ = service._build_hotkey()
    spec, listener = service._build_translate_hotkey(main)
    assert spec is not None and spec.keys == ("ctrl_r",)
    assert listener is not None


def test_translate_hotkey_cannot_duplicate_main(service):
    service.cfg["translate"]["enabled"] = True
    service.cfg["translate"]["hotkey"] = "alt_r"
    main, _ = service._build_hotkey()
    spec, listener = service._build_translate_hotkey(main)
    assert spec is None and listener is None


def test_translate_hotkey_bad_spec_is_ignored(service):
    service.cfg["translate"]["enabled"] = True
    service.cfg["translate"]["hotkey"] = "не-клавиша"
    main, _ = service._build_hotkey()
    spec, listener = service._build_translate_hotkey(main)
    assert spec is None and listener is None


def test_translate_flag_reaches_pipeline(monkeypatch):
    seen = {}

    def fake(raw, cfg=None, **kwargs):
        seen.update(kwargs)
        seen["raw"] = raw
        return pipeline.Result(raw=raw, text="Hello")

    monkeypatch.setattr(daemon, "build_engine", lambda cfg: StubEngine())
    monkeypatch.setattr(daemon.pipeline, "process_utterance", fake)
    cfg = _cfg()
    cfg["translate"]["target"] = "de"
    svc = daemon.DictationDaemon(cfg, dry=True)
    svc.process_clip(_clip(), "Telegram", hwnd=0, translate=True)
    assert seen["translate"] is True
    assert seen["target"] == "de"
    assert seen["app"] == "personal"


def test_style_detected_from_window_title_without_process(monkeypatch):
    seen = {}

    def fake(raw, cfg=None, **kwargs):
        seen.update(kwargs)
        return pipeline.Result(raw=raw, text="ok")

    monkeypatch.setattr(daemon, "build_engine", lambda cfg: StubEngine())
    monkeypatch.setattr(daemon.insert, "process_name", lambda hwnd: "code.exe")
    monkeypatch.setattr(daemon.pipeline, "process_utterance", fake)
    svc = daemon.DictationDaemon(_cfg(), dry=True)
    svc.process_clip(_clip(), "main.py - Visual Studio Code", hwnd=1)
    assert seen["app"] == "code"
    assert "пунктуац" in seen["style"]


def test_erase_count_for_previous_insertion():
    assert daemon._erase_count("Привет, мир. ") == 5
    assert daemon._erase_count("Привет, ") == 8
    assert daemon._erase_count("Привет") == 6
    assert daemon._erase_count("") == 0
    assert daemon._erase_count("   ") == 0
