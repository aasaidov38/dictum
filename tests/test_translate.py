"""Перевод диктовки через LLM-профили."""
from __future__ import annotations

import copy

from dictum import config as cfg_mod
from dictum import languages, pipeline


def cfg_with_provider() -> dict:
    cfg = copy.deepcopy(cfg_mod.DEFAULT_CONFIG)
    cfg["cleanup"]["punctuate"] = "off"
    cfg["providers"] = [{
        "id": "test", "label": "Test", "kind": "openai",
        "base_url": "http://127.0.0.1:9/v1", "model": "test-model",
        "enabled": True,
    }]
    return cfg


def test_languages_labels_and_normalize():
    assert languages.label("en") == "Английский"
    assert languages.label("xx") == "XX"
    assert "English" in languages.prompt_name("en")
    assert languages.normalize("de") == "de"
    assert languages.normalize("unknown") == languages.DEFAULT_TARGET


def test_translate_without_profile_falls_back_to_source():
    cfg = copy.deepcopy(cfg_mod.DEFAULT_CONFIG)
    cfg["providers"] = []
    cfg["cleanup"]["punctuate"] = "off"
    res = pipeline.translate_text("привет мир", cfg, target="en")
    assert res.level == "rules"
    assert res.text == "Привет мир."
    assert any("перевод недоступен" in note for note in res.notes)


def test_translate_with_llm_uses_target(monkeypatch):
    seen = {}
    from dictum.providers import ChainResult

    def fake(profiles, system, user, *, max_tokens):
        seen["system"] = system
        seen["user"] = user
        return ChainResult(text="Hello world.", provider_id="test", model="test-model")

    monkeypatch.setattr(pipeline, "complete_chain", fake)
    res = pipeline.translate_text("привет мир", cfg_with_provider(), target="en")
    assert res.level == "translate"
    assert res.text == "Hello world."
    assert res.provider_id == "test"
    assert "English" in seen["user"]
    assert "переведи" in seen["system"].lower()


def test_translate_failure_falls_back_to_source(monkeypatch):
    from dictum.providers import ChainResult

    monkeypatch.setattr(pipeline, "complete_chain",
                        lambda *a, **k: ChainResult(attempts=[("test", "нет сети")]))
    res = pipeline.translate_text("привет мир", cfg_with_provider(), target="en")
    assert res.level == "rules"
    assert res.text == "Привет мир."
    assert any("перевод недоступен" in note for note in res.notes)


def test_process_utterance_translate_flag(monkeypatch):
    seen = {}

    def fake(raw, cfg=None, *, target="en", app=None, style=None, terms=None):
        seen["target"] = target
        seen["raw"] = raw
        return pipeline.Result(raw=raw, text=f"<{target}>")

    monkeypatch.setattr(pipeline, "translate_text", fake)
    res = pipeline.process_utterance("привет", cfg_with_provider(),
                                     translate=True, target="de")
    assert seen == {"target": "de", "raw": "привет"}
    assert res.text == "<de>"
