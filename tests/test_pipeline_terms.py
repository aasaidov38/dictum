"""Пайплайн целиком: словарь терминов, структура и пользовательские замены."""
from __future__ import annotations

import copy

import pytest

from dictum import pipeline
from dictum.config import DEFAULT_CONFIG


def make_cfg(**cleanup):
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["cleanup"].update({"enabled": False, "punctuate": "off"})
    cfg["cleanup"].update(cleanup)
    return cfg


def run(text: str, **cleanup) -> str:
    return pipeline.process(text, make_cfg(**cleanup)).text


def test_glossary_turns_cyrillic_into_latin_names():
    out = run("открой гитхаб и докер", glossary=True, structure=False)
    assert "GitHub" in out
    assert "Docker" in out


def test_glossary_can_be_switched_off():
    out = run("открой гитхаб и докер", glossary=False, structure=False)
    assert "гитхаб" in out
    assert "GitHub" not in out


def test_glossary_does_not_touch_existing_latin():
    out = run("открой GitHub и Docker", glossary=True, structure=False)
    assert "GitHub" in out
    assert "Docker" in out


def test_user_dictionary_wins_over_glossary():
    # Пользователь назвал свой продукт «Хаб» — его замена важнее встроенной.
    out = run("зайди в гитхаб", glossary=True, structure=False,
              fixes={"гитхаб": "Хаб компании"})
    assert "Хаб компании" in out
    assert "GitHub" not in out


def test_own_spelling_survives_canonical_name():
    # Глоссарий уже написал «GitHub»; своё написание всё равно должно победить.
    out = run("мы переехали на гитхаб вчера", glossary=True, structure=False,
              fixes={"гитхаб": "Гитхаб Энтерпрайз"})
    assert "Гитхаб Энтерпрайз" in out
    assert "GitHub" not in out


def test_fix_that_contains_canonical_name_is_applied_once():
    # «гитхаб» -> «GitHub Actions»: каноническое название внутри замены
    # не должно попадать под замену второй раз.
    out = run("открой гитхаб", glossary=True, structure=False,
              fixes={"гитхаб": "GitHub Actions"})
    assert out == "Открой GitHub Actions."
    out = run("открой гитхаб", glossary=False, structure=False,
              fixes={"гитхаб": "GitHub Actions"})
    assert out == "Открой GitHub Actions."


def test_pipeline_survives_broken_glossary(monkeypatch):
    from dictum.cleanup import glossary

    def boom(_text):
        raise RuntimeError("сломано")

    monkeypatch.setattr(glossary, "apply", boom)
    out = run("открой гитхаб", glossary=True, structure=False)
    assert "гитхаб" in out  # без падения, просто без замены


def test_pipeline_survives_broken_structure(monkeypatch):
    import sys
    import types

    fake = types.ModuleType("dictum.cleanup.structure")

    def boom(_text, **_kw):
        raise RuntimeError("сломано")

    fake.structure = boom
    monkeypatch.setitem(sys.modules, "dictum.cleanup.structure", fake)
    out = run("открой гитхаб", glossary=True, structure=True)
    assert "GitHub" in out


def test_empty_input_returns_empty():
    assert run("") == ""
    assert run("   ") == ""
