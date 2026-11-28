"""Движок auto: откат GigaAM -> Whisper, повтор в демоне, выбор в конфиге."""
from __future__ import annotations

import numpy as np
import pytest

from dictum import audio, cli, daemon
from dictum import config as cfg_mod
from dictum import stt
from dictum.stt import AutoEngine, EngineError, Transcript


class Stub:
    """Движок-заглушка: ломается заданное число раз, потом работает."""

    def __init__(self, name: str, *, warmup_fails: int = 0, fails: int = 0) -> None:
        self.name = name
        self.warmup_fails = warmup_fails
        self.fails = fails
        self.calls = 0

    def warmup(self) -> None:
        if self.warmup_fails:
            self.warmup_fails -= 1
            raise EngineError(f"{self.name}: не загрузился")

    def transcribe(self, audio_, sample_rate=16000):  # noqa: ANN001
        self.calls += 1
        if self.fails:
            self.fails -= 1
            raise EngineError(f"{self.name}: сбой")
        return Transcript(text=f"текст от {self.name}", engine=self.name, audio_ms=500)


def _factory(engines: dict[str, Stub], made: list[str] | None = None):
    def make(name: str) -> Stub:
        if made is not None:
            made.append(name)
        eng = engines[name]
        if isinstance(eng, Exception):
            raise eng
        return eng

    return make


SAMPLES = np.zeros(8000, dtype=np.float32)


# --- auto: откат -------------------------------------------------------------

def test_auto_falls_back_to_whisper_when_gigaam_fails_to_load():
    giga = Stub("gigaam", fails=99)
    whisper = Stub("whisper")
    eng = AutoEngine({}, factory=_factory({"gigaam": giga, "whisper": whisper}))
    tr = eng.transcribe(SAMPLES)
    assert tr.engine == "whisper"
    assert eng.active_name == "whisper"
    # выбор запомнен: GigaAM больше не трогают
    eng.transcribe(SAMPLES)
    assert giga.calls == 1
    assert whisper.calls == 2


def test_auto_falls_back_on_warmup_and_on_factory_import_error():
    eng = AutoEngine({}, factory=_factory({"gigaam": Stub("gigaam", warmup_fails=1), "whisper": Stub("whisper")}))
    eng.warmup()
    assert eng.active_name == "whisper"

    broken = AutoEngine({}, factory=_factory({"gigaam": ImportError("нет torch"), "whisper": Stub("whisper")}))
    assert broken.transcribe(SAMPLES).engine == "whisper"


def test_auto_uses_gigaam_when_healthy_and_never_builds_whisper():
    made: list[str] = []
    eng = AutoEngine({}, factory=_factory({"gigaam": Stub("gigaam"), "whisper": Stub("whisper")}, made))
    assert eng.transcribe(SAMPLES).engine == "gigaam"
    assert made == ["gigaam"]


def test_auto_gives_up_when_every_engine_fails():
    eng = AutoEngine({}, factory=_factory({"gigaam": Stub("gigaam", fails=9), "whisper": Stub("whisper", fails=9)}))
    with pytest.raises(EngineError):
        eng.transcribe(SAMPLES)


def test_auto_does_not_hide_error_after_first_success():
    giga = Stub("gigaam")
    eng = AutoEngine({}, factory=_factory({"gigaam": giga, "whisper": Stub("whisper")}))
    eng.transcribe(SAMPLES)
    giga.fails = 1
    with pytest.raises(EngineError):  # поломку посреди работы решает вызывающий
        eng.transcribe(SAMPLES)
    eng.recover()
    assert eng.transcribe(SAMPLES).engine == "whisper"


def test_build_returns_auto_by_default_and_explicit_engines_directly(monkeypatch):
    assert cfg_mod.DEFAULT_CONFIG["stt"]["engine"] == "auto"
    assert isinstance(stt.build(cfg_mod.DEFAULT_CONFIG), AutoEngine)
    assert isinstance(stt.build({}), AutoEngine)
    monkeypatch.setattr(stt, "_build_one", lambda cfg, name, terms=None: Stub(name))
    assert not isinstance(stt.build({"stt": {"engine": "gigaam"}}), AutoEngine)
    assert stt.build({"stt": {"engine": "whisper"}}).name == "whisper"
    with pytest.raises(EngineError):
        monkeypatch.undo()
        stt.build({"stt": {"engine": "nope"}})


def test_explicit_gigaam_does_not_fall_back(monkeypatch):
    built: list[str] = []

    def one(cfg, name, terms=None):
        built.append(name)
        return Stub(name, fails=99)

    monkeypatch.setattr(stt, "_build_one", one)
    eng = stt.build({"stt": {"engine": "gigaam"}})
    with pytest.raises(EngineError):
        eng.transcribe(SAMPLES)
    assert built == ["gigaam"]  # Whisper даже не создавался


# --- демон: один повтор ------------------------------------------------------

def _daemon(monkeypatch, engines, *, auto: bool):
    if auto:
        eng = AutoEngine({}, factory=_factory(engines))
        eng.transcribe(SAMPLES)  # первый успех: дальше ошибки считаются поломкой посреди работы
    else:
        eng = engines["gigaam"]
    monkeypatch.setattr(daemon, "build_engine", lambda cfg: eng)
    svc = daemon.DictationDaemon({"cleanup": {"enabled": False}, "stt": {"engine": "gigaam"}}, dry=True)
    return svc, eng


def _clip():
    t = np.arange(16000) / 16000
    return audio.Clip((0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32), 16000)


def test_daemon_retries_once_on_next_engine_in_chain(monkeypatch):
    giga, whisper = Stub("gigaam"), Stub("whisper")
    svc, _ = _daemon(monkeypatch, {"gigaam": giga, "whisper": whisper}, auto=True)
    giga.fails = 1
    out = svc.process_clip(_clip())
    assert "whisper" in out
    assert (giga.calls, whisper.calls) == (2, 1)  # 1 успешный прогрев + 1 сбой; Whisper принял то же аудио


def test_daemon_does_not_loop_when_retry_also_fails(monkeypatch):
    giga, whisper = Stub("gigaam"), Stub("whisper", fails=99)
    svc, _ = _daemon(monkeypatch, {"gigaam": giga, "whisper": whisper}, auto=True)
    giga.fails = 1
    with pytest.raises(EngineError):
        svc.process_clip(_clip())
    assert whisper.calls == 1  # ровно одна повторная попытка


def test_daemon_rebuilds_explicit_engine_and_retries_once(monkeypatch):
    first = Stub("gigaam", fails=1)
    second = Stub("gigaam")
    engines = iter([first, second])
    monkeypatch.setattr(daemon, "build_engine", lambda cfg: next(engines))
    svc = daemon.DictationDaemon({"cleanup": {"enabled": False}}, dry=True)
    assert "gigaam" in svc.process_clip(_clip())
    assert (first.calls, second.calls) == (1, 1)

    # сбой и у пересозданного: исключение наружу, без третьей попытки
    bad = [Stub("gigaam", fails=9), Stub("gigaam", fails=9)]
    engines = iter(bad)
    svc = daemon.DictationDaemon({"cleanup": {"enabled": False}}, dry=True)
    with pytest.raises(EngineError):
        svc.process_clip(_clip())
    assert (bad[0].calls, bad[1].calls) == (1, 1)


# --- конфиг и CLI ------------------------------------------------------------

@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("DICTUM_HOME", str(tmp_path))
    return tmp_path


def test_config_persists_mic_and_engine(home):
    cfg = cfg_mod.load()
    assert cfg["stt"]["engine"] == "auto"
    cfg_mod.set_engine(cfg, "Whisper")
    cfg_mod.set_input_device(cfg, 9)
    cfg_mod.save(cfg)
    again = cfg_mod.load()
    assert again["stt"]["engine"] == "whisper"
    assert again["ui"]["input_device"] == 9
    assert cfg_mod.input_device(again) == 9
    with pytest.raises(ValueError):
        cfg_mod.set_engine(again, "vosk")


def test_input_device_zero_is_not_lost(home):
    cfg = cfg_mod.load()
    cfg["stt"]["input_device"] = 3  # старое значение не должно перебивать новый выбор
    cfg_mod.set_input_device(cfg, 0)
    assert cfg_mod.input_device(cfg) == 0


def test_cli_engine_and_mic(home, monkeypatch, capsys):
    assert cli.main(["engine", "gigaam"]) == 0
    assert cfg_mod.load()["stt"]["engine"] == "gigaam"
    assert cli.main(["engine", "bogus"]) == 2
    assert cfg_mod.load()["stt"]["engine"] == "gigaam"

    devices = [{"index": 9, "name": "Тестовый микрофон", "channels": 1, "rate": 48000, "default": False}]
    monkeypatch.setattr(audio, "list_input_devices", lambda: devices)
    assert cli.main(["mic"]) == 0
    assert "Тестовый микрофон" in capsys.readouterr().out
    assert cli.main(["mic", "9"]) == 0
    assert cfg_mod.load()["ui"]["input_device"] == 9
    assert cli.main(["mic", "5"]) == 2  # такого устройства нет
    assert cfg_mod.load()["ui"]["input_device"] == 9
    assert cli.main(["mic", "default"]) == 0
    assert cfg_mod.load()["ui"]["input_device"] is None


def test_cli_check_dry_says_mic_not_checked(home, monkeypatch, capsys):
    monkeypatch.setattr(stt, "_build_one", lambda cfg, name, terms=None: Stub(name))
    assert cli.main(["check", "--dry"]) == 0
    out = capsys.readouterr().out
    assert "НЕ проверялся" in out
    assert "реально использован gigaam" in out
