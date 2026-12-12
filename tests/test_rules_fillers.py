"""Слова-паразиты и повторы: что правила вычищают без модели."""
from __future__ import annotations

import pytest

from dictum.cleanup import rules


@pytest.mark.parametrize("filler", [
    "э-э-э", "ээээ", "м-м-м", "так вот", "короче говоря", "как говорится",
])
def test_common_hesitations_are_removed(filler):
    text = f"нам {filler} нужно закрыть задачу"
    assert filler not in rules.clean(text).lower()


def test_kak_ego_is_real_words():
    # «как его настроить» — вопрос, а не паразит: раньше «как его» удалялось
    # всегда и фраза превращалась в «Покажи, настроить».
    assert rules.clean("Покажи, как его настроить.") == "Покажи, как его настроить."
    assert rules.clean("Как его перезапустить?") == "Как его перезапустить?"


def test_words_containing_filler_are_not_touched():
    # «вотчина» и «нумерология» содержат «вот» и «ну», но это не паразиты.
    assert rules.clean("вотчина большая") == "Вотчина большая."
    assert rules.clean("нумерология интересна") == "Нумерология интересна."


def test_filler_in_the_middle_of_a_phrase_survives():
    # В середине «вот этот» — указание, а не паразит.
    out = rules.clean("он сказал что вот этот файл нужен")
    assert "вот этот" in out.lower()


def test_clean_does_not_touch_empty_text():
    assert rules.clean("") == ""
    assert rules.clean("   ") == ""


def test_stats_count_removed_fillers():
    stats = rules.CleanStats()
    rules.clean("э-э-э нам так вот нужно закрыть задачу", stats=stats)
    assert stats.removed_fillers >= 2
    assert any("филлер" in note for note in stats.notes)
