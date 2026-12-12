"""Тесты офлайн-сборки перечисления в список.

Модуль детерминирован: ни модели, ни сети. Поэтому все кейсы — точные
сравнения. Отдельно проверяем идемпотентность, границы min_items/max_items,
сохранность латиницы и чисел и то, что на мусоре функция не бросает.
"""
from __future__ import annotations

import re

import pytest

from dictum.cleanup.structure import is_enumerated, structure

# Пример из условия: перечисление одной фразой без знаков.
THREE_THINGS = (
    "надо сделать три вещи первое проверить логи второе обновить конфиг "
    "и третье перезапустить сервис"
)
THREE_THINGS_LIST = (
    "Надо сделать три вещи:\n"
    "- проверить логи;\n"
    "- обновить конфиг;\n"
    "- перезапустить сервис."
)

# Тот же список, но уже размеченный тире и точками.
THREE_THINGS_DASHED = (
    "Первое — проверить логи. Второе — обновить конфиг. "
    "Третье — перезапустить сервис."
)


def _words(text: str) -> list[str]:
    """Слова в нижнем регистре — для проверки, что ничего не потерялось.

    Одиночный дефис — это маркер пункта, а не слово, поэтому его пропускаем.
    """
    return [word for word in re.findall(r"[\w-]+", text.lower()) if word != "-"]


# --- примеры из условия ----------------------------------------------------


def test_full_example_from_task():
    assert structure(THREE_THINGS) == (THREE_THINGS_LIST, True)


def test_already_dashed_text_uses_same_ordinals():
    out, changed = structure(THREE_THINGS_DASHED)
    assert changed
    assert out == "- проверить логи;\n- обновить конфиг;\n- перезапустить сервис."


def test_plain_phrase_is_not_touched():
    src = "Позвони Диме завтра."
    assert structure(src) == (src, False)


def test_single_item_is_not_a_list():
    src = "Первое — купить хлеб."
    assert structure(src) == (src, False)
    assert not is_enumerated(src)


def test_latin_case_is_preserved():
    src = "первое открыть GitHub, второе запушить, третье закрыть задачу"
    out, changed = structure(src)
    assert changed
    assert out == "- открыть GitHub;\n- запушить;\n- закрыть задачу."


def test_latin_first_word_is_preserved():
    src = "первое GitHub проверить, второе API обновить, третье VS Code открыть"
    out, changed = structure(src)
    assert changed
    assert out == "- GitHub проверить;\n- API обновить;\n- VS Code открыть."


def test_cyrillic_abbreviation_is_preserved():
    src = "первое АСУ проверить, второе обновить конфиг, третье перезапустить сервис"
    out, changed = structure(src)
    assert changed
    assert out.startswith("- АСУ проверить;")


def test_numbers_are_preserved():
    src = "первое 5 задач, второе 3 задачи, третье 1 задача"
    assert structure(src) == ("- 5 задач;\n- 3 задачи;\n- 1 задача.", True)


def test_decimal_version_is_not_a_marker():
    src = "первое обновить до 2.4.1, второе проверить логи, третье перезапустить сервис"
    out, changed = structure(src)
    assert changed
    assert "2.4.1" in out


# --- вводная фраза ----------------------------------------------------------


def test_intro_gets_colon_and_capital():
    src = ("надо сделать три вещи, первое проверить логи, "
           "второе обновить конфиг, третье перезапустить сервис")
    out, changed = structure(src)
    assert changed
    assert out.splitlines()[0] == "Надо сделать три вещи:"
    assert out.count(":") == 1


def test_existing_colon_is_not_doubled():
    src = "Три вещи: первое проверить логи, второе обновить конфиг, третье перезапустить сервис"
    out, changed = structure(src)
    assert changed
    assert out.startswith("Три вещи:")
    assert out.count(":") == 1


def test_intro_starting_with_number_is_not_capitalized_mid_phrase():
    src = "3 вещи первое проверить логи, второе обновить конфиг, третье перезапустить сервис"
    out, changed = structure(src)
    assert changed
    assert out.startswith("3 вещи:")


def test_existing_uppercase_in_intro_is_kept():
    src = ("НАДО СДЕЛАТЬ ТРИ ВЕЩИ первое проверить логи, "
           "второе обновить конфиг, третье перезапустить сервис")
    out, changed = structure(src)
    assert changed
    assert out.startswith("НАДО СДЕЛАТЬ ТРИ ВЕЩИ:")


def test_no_intro_when_list_starts_from_ordinal():
    out, changed = structure(THREE_THINGS_DASHED)
    assert changed
    assert not out.startswith(":")


# --- вид пунктов ------------------------------------------------------------


def test_item_lead_is_lowercased():
    src = ("Первое — Проверить логи. Второе — Обновить конфиг. "
           "Третье — Перезапустить сервис.")
    out, changed = structure(src)
    assert changed
    assert out == "- проверить логи;\n- обновить конфиг;\n- перезапустить сервис."


def test_terminal_punctuation_is_normalized():
    src = ("первое — проверить логи. второе — обновить конфиг; "
           "третье — перезапустить сервис!")
    out, changed = structure(src)
    assert changed
    assert out == "- проверить логи;\n- обновить конфиг;\n- перезапустить сервис."


def test_multiline_source_is_collapsed():
    src = ("Первое — проверить\nлоги. Второе — обновить\nконфиг. "
           "Третье — перезапустить\nсервис.")
    out, changed = structure(src)
    assert changed
    assert out == "- проверить логи;\n- обновить конфиг;\n- перезапустить сервис."


def test_period_after_ordinal_is_removed():
    src = ("Первое. Проверить логи. Второе. Обновить конфиг. "
           "Третье. Перезапустить сервис.")
    out, changed = structure(src)
    assert changed
    assert out == "- проверить логи;\n- обновить конфиг;\n- перезапустить сервис."


def test_empty_item_is_skipped():
    src = ("первое — , второе — проверить логи, третье — обновить конфиг, "
           "четвёртое — перезапустить сервис")
    out, changed = structure(src)
    assert changed
    assert out == "- проверить логи;\n- обновить конфиг;\n- перезапустить сервис."


def test_empty_items_do_not_count_toward_min():
    src = "первое — , второе — , третье — сделать"
    assert structure(src) == (src, False)


def test_all_ordinals_without_content_is_not_a_list():
    src = "первое второе третье"
    assert structure(src) == (src, False)


# --- семейства маркеров -----------------------------------------------------


def test_adverb_ordinals():
    src = ("Во-первых, проверить логи. Во-вторых, обновить конфиг. "
           "В-третьих, перезапустить сервис.")
    out, changed = structure(src)
    assert changed
    assert out == "- проверить логи;\n- обновить конфиг;\n- перезапустить сервис."


def test_numeric_ordinals():
    src = "1) проверить логи 2) обновить конфиг 3) перезапустить сервис"
    out, changed = structure(src)
    assert changed
    assert out == "- проверить логи;\n- обновить конфиг;\n- перезапустить сервис."


def test_words_are_preserved():
    out, changed = structure(THREE_THINGS)
    assert changed
    dropped = {"первое", "второе", "третье", "и"}
    assert _words(out) == [word for word in _words(THREE_THINGS) if word not in dropped]


def test_gap_in_ordinals_allowed_when_count_is_enough():
    # По контракту достаточно либо подряд идущих порядковых, либо их количества.
    src = "первое проверить логи, третье обновить конфиг, пятое перезапустить сервис"
    out, changed = structure(src)
    assert changed
    assert out == "- проверить логи;\n- обновить конфиг;\n- перезапустить сервис."


def test_adverb_ordinals_with_space_instead_of_dash():
    src = ("во первых проверить логи во вторых обновить конфиг "
           "в третьих перезапустить сервис")
    out, changed = structure(src)
    assert changed
    assert out == "- проверить логи;\n- обновить конфиг;\n- перезапустить сервис."


# --- границы min_items / max_items -----------------------------------------


def test_two_items_below_default_min():
    src = "первое проверить логи, второе обновить конфиг"
    assert structure(src) == (src, False)
    assert not is_enumerated(src)


def test_min_items_can_be_lowered():
    src = "первое проверить логи, второе обновить конфиг"
    assert structure(src, min_items=2) == (
        "- проверить логи;\n- обновить конфиг.", True)


def test_max_items_rejects_long_enumeration():
    assert structure(THREE_THINGS, max_items=2) == (THREE_THINGS, False)


def test_max_items_boundary_is_allowed():
    out, changed = structure(THREE_THINGS, max_items=3)
    assert changed
    assert out == THREE_THINGS_LIST


def test_eleven_word_items_are_refused_by_default():
    ordinals = (
        "первое", "второе", "третье", "четвёртое", "пятое", "шестое",
        "седьмое", "восьмое", "девятое", "десятое", "одиннадцатое",
    )
    src = ", ".join(f"{ordinal} пункт {number}" for number, ordinal in enumerate(ordinals, 1))
    assert structure(src) == (src, False)


def test_eleven_numeric_items_are_refused_by_default():
    src = " ".join(f"{number}) шаг {number}" for number in range(1, 12))
    out, changed = structure(src)
    assert changed is False
    assert out == src


def test_broken_limits_do_not_crash():
    assert structure(THREE_THINGS, min_items=0)[1] is False
    assert structure(THREE_THINGS, max_items=0)[1] is False
    assert structure(THREE_THINGS, min_items=5, max_items=1)[1] is False
    assert structure(THREE_THINGS, min_items="мусор", max_items=None)[1] is True


# --- идемпотентность и готовый список --------------------------------------


@pytest.mark.parametrize("src", [
    THREE_THINGS,
    THREE_THINGS_DASHED,
    "1) проверить логи 2) обновить конфиг 3) перезапустить сервис",
])
def test_structure_is_idempotent(src):
    once, changed = structure(src)
    assert changed
    again, changed_again = structure(once)
    assert changed_again is False
    assert again == once


def test_ready_bullet_list_is_not_touched():
    src = THREE_THINGS_LIST
    assert structure(src) == (src, False)


# --- is_enumerated ----------------------------------------------------------


@pytest.mark.parametrize("src", [
    THREE_THINGS,
    THREE_THINGS_DASHED,
    "1) раз 2) два 3) три",
    "во-первых раз, во-вторых два, в-третьих три",
])
def test_is_enumerated_true(src):
    assert is_enumerated(src) is True


@pytest.mark.parametrize("src", [
    "Позвони Диме завтра.",
    "Первое — купить хлеб.",
    "первое проверить логи, второе обновить конфиг",
    "просто текст без списка",
    "",
    "   ",
])
def test_is_enumerated_false(src):
    assert is_enumerated(src) is False


# --- мусор и крайние входы --------------------------------------------------


def test_empty_and_whitespace_text():
    assert structure("") == ("", False)
    assert structure("   \n\t ") == ("   \n\t ", False)
    assert not is_enumerated("")


def test_text_without_letters():
    for src in ("... !!! ???", "— – —", "123 456", "🙂 🙂 🙂"):
        assert structure(src) == (src, False)


def test_non_string_is_safe():
    for value in (None, 123, b"bytes", [], object()):
        assert structure(value) == ("", False)  # type: ignore[arg-type]
        assert is_enumerated(value) is False  # type: ignore[arg-type]


def test_huge_junk_does_not_throw():
    src = "а" * 10_000
    assert structure(src) == (src, False)
    assert not is_enumerated(src)


def test_huge_repeated_ordinals_do_not_throw():
    src = "первое " * 2_000
    out, changed = structure(src)
    assert changed is False
    assert out == src


def test_huge_valid_enumeration_refused_by_max_items():
    src = " ".join(f"{number}) шаг {number}" for number in range(1, 50))
    out, changed = structure(src)
    assert changed is False
    assert out == src

def test_closing_paren_of_word_marker_does_not_leak():
    src = "первое) открыть файл 2) сохранить 3) закрыть"
    out, changed = structure(src)
    assert changed is True
    assert out == "- открыть файл;\n- сохранить;\n- закрыть."
