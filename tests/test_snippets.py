"""Сниппеты: короткая фраза превращается в длинный текст.

Проверяем чистое расширение (без Tk, микрофона и моделей) и место в пайплайне:
сниппеты идут последними, поэтому ни правила, ни структура их текст не портят.
"""
from __future__ import annotations

import copy
from datetime import datetime

from dictum import pipeline
from dictum.cleanup import snippets
from dictum.config import DEFAULT_CONFIG


def make_cfg(**cleanup):
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["cleanup"].update({"enabled": False, "punctuate": "off"})
    cfg["cleanup"].update(cleanup)
    return cfg


def run(text: str, **cleanup) -> str:
    return pipeline.process(text, make_cfg(**cleanup)).text


def test_simple_expansion():
    assert snippets.expand("мой адрес", {"мой адрес": "Иркутск, Ленина 1"}) == "Иркутск, Ленина 1"


def test_case_insensitive_and_punctuation():
    out = snippets.expand("Мой Адрес, пожалуйста", {"мой адрес": "Иркутск"})
    assert out == "Иркутск, пожалуйста"


def test_whole_words_only():
    assert snippets.expand("мой адресок", {"мой адрес": "Иркутск"}) == "мой адресок"
    assert snippets.expand("адресат", {"адрес": "Иркутск"}) == "адресат"


def test_longest_trigger_wins():
    snips = {"адрес": "короткий", "мой адрес": "длинный"}
    assert snippets.expand("мой адрес", snips) == "длинный"


def test_two_snippets_in_one_phrase():
    snips = {"подпись": "Иван", "должность": "инженер"}
    assert snippets.expand("подпись и должность", snips) == "Иван и инженер"


def test_variables_date_time():
    now = datetime(2026, 1, 5, 9, 5)
    variables = snippets.build_variables(now=now, name="Иван Петров")
    text = "{{date}} {{date_iso}} {{date_long}} {{time}} {{weekday}}"
    assert snippets.expand(text, {}) == text  # без триггеров текст не трогаем
    expanded = snippets.expand("дата", {"дата": text}, variables)
    assert expanded == "05.01.2026 2026-01-05 5 января 2026 09:05 понедельник"


def test_variables_name_and_clipboard():
    variables = snippets.build_variables(name="Иван Петров", clipboard="вставка")
    assert snippets.expand("кто", {"кто": "{{name}} / {{first_name}}"}, variables) == "Иван Петров / Иван"
    assert snippets.expand("буфер", {"буфер": "{{clipboard}}"}, variables) == "вставка"


def test_clipboard_is_capped():
    variables = snippets.build_variables(clipboard="я" * 5000)
    out = snippets.expand("буфер", {"буфер": "{{clipboard}}"}, variables)
    assert len(out) == snippets.MAX_CLIPBOARD


def test_unknown_variable_stays():
    assert snippets.expand("x", {"x": "{{nope}}"}, {}) == "{{nope}}"


def test_normalize_drops_empty_and_long():
    out = snippets.normalize({"": "текст", " " : "x", "ок": " ", "a" * 101: "x", "имя": "Иван"})
    assert out == {"имя": "Иван"}


def test_no_snippets_no_change():
    text = "обычный текст без сниппетов"
    assert snippets.expand(text, {}) == text


def test_triggered_reports_matches():
    snips = {"мой адрес": "x", "адрес": "y"}
    assert snippets.triggered("мой адрес", snips) == ["мой адрес"]
    assert snippets.triggered("адрес", snips) == ["адрес"]


def test_pipeline_expands_after_fixes_and_structure():
    # Замена словаря сработала раньше, сниппет поймал уже каноническое слово.
    out = run("скажи адрес", glossary=False, structure=False,
              fixes={"адрес": "ADDR"}, snippets={"ADDR": "Иркутск, Ленина 1"})
    assert "Иркутск, Ленина 1" in out
    assert "ADDR" not in out


def test_pipeline_snippet_text_is_not_structured():
    # Структура уже отработала: текст сниппета не превращается в список.
    out = run("скинь список", glossary=False, structure=True,
              snippets={"список": "первое проверить логи второе обновить конфиг"})
    assert "первое проверить логи" in out
    assert "\n- " not in out


def test_pipeline_without_snippets_unchanged():
    assert run("просто текст.", glossary=False, structure=False).lower() == "просто текст."
