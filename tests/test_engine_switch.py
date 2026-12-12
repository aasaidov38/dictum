"""Смена движка: выгрузка старого, поколения прогрева, термины, пунктуация."""
from __future__ import annotations

import copy
import threading

import pytest

from dictum import config as cfg_mod
from dictum import daemon, stt
from dictum.cleanup import punctuate
from dictum.stt import AutoEngine, EngineClosed, EngineError, Transcript, merge_terms
from dictum.stt.whisper_engine import WhisperEngine


class Eng:
    """Движок-заглушка: прогрев можно подвесить, выгрузку — посчитать."""

    def __init__(self, name="fake", block=False):  # noqa: ANN001
        self.name = name
        self.unloaded = 0
        self.warmed = 0
        self.entered = threading.Event()
        self.gate = threading.Event()
        if not block:
            self.gate.set()
        self.fail = False

    def warmup(self) -> None:
        self.entered.set()
        self.gate.wait(5)
        self.warmed += 1

    def unload(self) -> None:
        self.unloaded += 1

    def transcribe(self, samples, sample_rate=16000):  # noqa: ANN001, ANN201
        if self.fail:
            raise EngineError("сломан")
        return Transcript(text=self.name, engine=self.name)


@pytest.fixture
def make(monkeypatch):  # noqa: ANN001, ANN201
    """DictationDaemon с очередью заранее заданных движков."""
    queue_: list[Eng] = []
    monkeypatch.setattr(daemon, "build_engine", lambda cfg, **kw: queue_.pop(0))
    monkeypatch.setattr(daemon.audio, "Recorder", lambda *a, **k: None)

    def factory(*engines):  # noqa: ANN002, ANN202
        queue_.extend(engines)
        cfg = copy.deepcopy(cfg_mod.DEFAULT_CONFIG)
        cfg["cleanup"]["punctuate"] = "off"
        return daemon.DictationDaemon(cfg)

    return factory


def test_switch_unloads_old_and_old_warmup_never_runs_after(make, monkeypatch):  # noqa: ANN001
    old, new = Eng("old", block=True), Eng("new")
    d = make(old, new)
    d.warmup()
    assert old.entered.wait(2)  # старый прогрев завис посреди загрузки
    old_thread = d._warmup_thread
    d.cfg["stt"]["engine"] = "whisper"
    monkeypatch.setattr(daemon, "ENGINE_JOIN_TIMEOUT_S", 0.05)
    d._apply_engine_change("auto")
    assert old.unloaded == 1
    assert d.engine is new
    assert d._engine_gen == 1
    old.gate.set()  # старая загрузка наконец закончилась
    old_thread.join(2)
    assert not old_thread.is_alive()
    d._warmup_thread.join(2)
    assert old.warmed == 1 and new.warmed == 1  # новый прогрет; старый ничего «поверх» не делал


def test_stale_warmup_skips_heavy_phases(make, monkeypatch):  # noqa: ANN001
    old, new = Eng("old"), Eng("new")
    d = make(old, new)
    d.cfg["cleanup"]["punctuate"] = "auto"
    calls = []
    monkeypatch.setattr(punctuate, "prefetch", lambda: calls.append("punct"))
    d._engine_gen += 1  # поколение изменилось до старта потока
    d._warmup(0, old)
    assert old.warmed == 0 and calls == []
    d._warmup_punctuation(0)
    assert calls == []


def test_warmup_does_not_load_punctuation_after_gen_change(make, monkeypatch):  # noqa: ANN001
    eng = Eng("a", block=True)
    d = make(eng)
    d.cfg["cleanup"]["punctuate"] = "auto"
    calls = []
    monkeypatch.setattr(punctuate, "prefetch", lambda: calls.append("punct"))
    t = threading.Thread(target=d._warmup, args=(0, eng))
    t.start()
    assert eng.entered.wait(2)
    d._engine_gen += 1
    eng.gate.set()
    t.join(2)
    assert calls == []


def test_recover_does_not_overwrite_newer_engine(make):  # noqa: ANN001
    old, new = Eng("old"), Eng("new")
    d = make(old, new)
    d.cfg["stt"]["engine"] = "whisper"
    gen = d._engine_gen
    d.engine = new       # движок уже сменили
    d._engine_gen += 1
    assert d._recover_engine(old, gen) is new
    assert d.engine is new


def test_transcribe_reads_engine_once_and_recovers(make):  # noqa: ANN001
    broken, fresh = Eng("broken"), Eng("fresh")
    broken.fail = True
    d = make(broken, fresh)
    d.cfg["stt"]["engine"] = "whisper"
    assert d._transcribe([0.0] * 200).text == "fresh"
    assert d.engine is fresh and broken.unloaded == 1


def test_transcribe_after_switch_mid_flight_uses_new_engine(make):  # noqa: ANN001
    old, new = Eng("old"), Eng("new")

    def die(samples, sample_rate=16000):  # noqa: ANN001, ANN202
        d.engine, d._engine_gen = new, d._engine_gen + 1  # смена прямо во время распознавания
        raise EngineError("выгружен")

    old.transcribe = die
    d = make(old)
    assert d._transcribe([0.0] * 200).text == "new"


# --- настоящие движки ---------------------------------------------------

def test_whisper_unload_blocks_reload(monkeypatch):  # noqa: ANN001
    eng = WhisperEngine()
    eng._model = object()
    loads = []
    monkeypatch.setattr(eng, "_load", lambda: loads.append(1))
    eng.unload()
    assert eng._model is None
    with pytest.raises(EngineClosed):
        eng._ensure()
    assert loads == []


def test_whisper_unload_during_load_drops_weights(monkeypatch):  # noqa: ANN001
    eng = WhisperEngine()

    def slow_load():  # noqa: ANN202
        eng.unload()  # выгрузка пришла, пока веса читались
        eng._model = object()

    monkeypatch.setattr(eng, "_load", slow_load)
    with pytest.raises(EngineClosed):
        eng._ensure()
    assert eng._model is None


def test_auto_unload_unloads_inner_and_stays_closed():
    built = []

    class Inner(Eng):
        pass

    def factory(name):  # noqa: ANN001, ANN202
        e = Inner(name)
        built.append(e)
        return e

    auto = AutoEngine({}, chain=("a", "b"), factory=factory)
    auto.warmup()
    auto.unload()
    assert built[0].unloaded == 1
    with pytest.raises(EngineClosed):
        auto.warmup()  # выгрузка не принимается за поломку и не откатывает на «b»
    assert len(built) == 1


# --- термины ------------------------------------------------------------

def test_merge_terms_user_first_dedup_limit():
    out = merge_terms(["Zeta", "github", "Zeta"], ["GitHub", "Docker", "ZETA"], limit=3)
    assert out == ["Zeta", "github", "Docker"]


def test_terms_from_config_user_first_and_builtin_fill(monkeypatch):  # noqa: ANN001
    from dictum.cleanup import glossary

    monkeypatch.setattr(glossary, "known_terms", lambda: [f"B{i}" for i in range(100)] + ["Own1"])
    cfg = {"cleanup": {"terms": ["Own1", "Own2", " "], "glossary": True}}
    terms = stt.terms_from_config(cfg)
    assert terms[:2] == ["Own1", "Own2"]
    assert len(terms) == stt.MAX_PROMPT_TERMS
    assert terms.count("Own1") == 1 and terms[2] == "B0"
    cfg["cleanup"]["glossary"] = False
    assert stt.terms_from_config(cfg) == ["Own1", "Own2"]


def test_whisper_prompt_keeps_user_terms():
    user = [f"U{i}" for i in range(5)]
    eng = WhisperEngine(terms=merge_terms(user, [f"B{i}" for i in range(200)]))
    assert eng.terms[:5] == user and len(eng.terms) == stt.MAX_PROMPT_TERMS
    assert eng.initial_prompt.startswith("Термины: U0, U1")


def test_terms_change_rebuilds_engine(make):  # noqa: ANN001
    old, new = Eng("old"), Eng("new")
    d = make(old, new)
    d.cfg["stt"]["engine"] = "whisper"
    before = stt.terms_from_config(d.cfg)
    d.cfg["cleanup"]["terms"] = ["МойТермин"]
    d._apply_engine_change("whisper", before)
    assert d.engine is new and old.unloaded == 1
    d._warmup_thread.join(2)


def test_terms_unchanged_keeps_engine(make):  # noqa: ANN001
    old = Eng("old")
    d = make(old)
    d.cfg["stt"]["engine"] = "whisper"
    d._apply_engine_change("whisper", stt.terms_from_config(d.cfg))
    assert d.engine is old and old.unloaded == 0


# --- пунктуация ---------------------------------------------------------

def test_punctuation_not_reloaded_after_unload(monkeypatch):  # noqa: ANN001
    loads = []

    class Fake:
        def punctuate_words(self, words):  # noqa: ANN001, ANN202
            return words

    def load(*, local_only=True):  # noqa: ANN001, ANN202
        loads.append(1)
        return Fake()

    monkeypatch.setattr(punctuate, "_load", load)
    assert punctuate.is_available() and loads == [1]
    assert punctuate.unload() is True
    assert punctuate.is_available() is False  # запоздавший прогрев/проверка не грузит веса
    punctuate.prefetch().join(2)
    assert loads == [1]
    punctuate.enable()
    assert punctuate.is_available() and loads == [1, 1]


def test_punctuation_unload_during_load_drops_model(monkeypatch):  # noqa: ANN001
    def load(*, local_only=True):  # noqa: ANN001, ANN202
        punctuate.unload()  # выключили, пока веса читались
        return object()

    monkeypatch.setattr(punctuate, "_load", load)
    assert punctuate.is_available() is False
    assert punctuate._model is None


def test_daemon_reenables_punctuation_on_mode_switch(make, monkeypatch):  # noqa: ANN001
    d = make(Eng())
    punctuate.unload()
    d.cfg["cleanup"]["punctuate"] = "auto"
    monkeypatch.setattr(punctuate, "prefetch", lambda: None)
    monkeypatch.setattr(punctuate, "is_available", lambda: True)
    d._apply_punctuation_change("off")
    assert punctuate._disabled is False
