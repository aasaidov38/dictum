"""Проверки поведения каскада на тексте, который уже размечен распознавателем.

Whisper ставит точки и заглавные сам, GigaAM отдаёт голые слова — маршрутизация
обязана учитывать эту разницу, иначе платим за LLM там, где нечего чинить.
"""
from __future__ import annotations

from dictum.cleanup import guard, router, rules


def test_enumeration_gets_dash_instead_of_comma():
    raw = "Надо сделать три вещи. Первое, проверить логи. Второе, обновить конфиг. И третье, перезапустить сервис."
    out = rules.clean(raw)
    assert "Первое — проверить логи" in out
    assert "Второе — обновить конфиг" in out
    assert "И третье — перезапустить сервис" in out
    assert "Первое," not in out


def test_enumeration_dash_works_without_capitals():
    out = rules.clean("первое, проверить логи. второе, обновить конфиг")
    assert "Первое — проверить логи" in out
    assert "Второе — обновить конфиг" in out


def test_enumeration_rule_keeps_plain_comma_mid_sentence():
    out = rules.clean("Я сделал первое, что просили")
    assert "первое, что просили" in out


def test_punctuated_text_with_relative_clause_stays_on_rules():
    raw = "Дом, который стоит на углу, продаётся."
    assert router.looks_punctuated(raw)
    decision = router.decide(raw)
    assert decision.level == "rules"


def test_bare_relative_clause_goes_to_llm():
    raw = "дом который стоит на углу продается"
    assert not router.looks_punctuated(raw)
    assert router.decide(raw).level == "llm_tight"


def test_short_punctuated_phrase_needs_no_llm():
    raw = "Привет. Отправь отчёт завтра."
    cleaned = rules.clean(raw)
    assert router.decide(raw).level == "rules"
    assert router.needs_llm(raw, cleaned) is False


def test_correction_still_goes_to_llm():
    raw = "позвони в среду, нет, в четверг"
    assert router.decide(raw).level == "llm_tight"


def test_very_long_text_goes_to_full_llm():
    raw = "слово " * 40 + "конец"
    assert router.decide(raw).level == "llm_full"


def test_guard_rejects_lost_yo():
    res = guard.check("Отчёт готов, ёлка стоит.", "Отчет готов, елка стоит.")
    assert res.ok is False
    assert "ё" in res.reason


def test_guard_accepts_text_that_keeps_yo():
    res = guard.check("Отчёт готов.", "Отчёт готов.")
    assert res.ok is True


def test_guard_still_accepts_text_without_yo():
    res = guard.check("Дом стоит на углу.", "Дом стоит на углу.")
    assert res.ok is True  # в исходнике ё не было — терять нечего


def test_guard_rejects_yo_loss_even_in_bare_text():
    res = guard.check("Дом продаётся", "Дом продается")
    assert res.ok is False


def test_short_punctuated_enumeration_stays_on_rules():
    raw = "Надо сделать три вещи. Первое, проверить логи. Второе, обновить конфиг. И третье, перезапустить сервис."
    assert router.decide(raw).level == "rules"
    assert router.needs_llm(raw, rules.clean(raw)) is False

def test_enumeration_dash_without_comma_after_punctuation_model():
    """Модель пунктуации не ставит запятую после порядкового слова — тире ставим сами."""
    out = rules.clean("Надо сделать три вещи. Первое проверить логи. Второе обновить конфиг. И третье перезапустить сервис.")
    assert "Первое — проверить логи" in out
    assert "Второе — обновить конфиг" in out


def test_single_ordinal_is_not_an_enumeration():
    out = rules.clean("Первое впечатление было хорошим, и мы поехали дальше.")
    assert "Первое впечатление" in out
    assert "Первое —" not in out


def test_fixes_dictionary_replaces_word_but_not_part_of_it():
    from dictum import pipeline

    cfg = {"cleanup": {"fixes": {"конфик": "конфиг"}, "punctuate": "off"},
           "providers": [], "routing": {"cleanup": [], "structure": []}}
    res = pipeline.process("обнови конфик и проверь конфигурацию", cfg, use_llm=False)
    assert "конфиг" in res.text
    assert "конфигурацию" in res.text
