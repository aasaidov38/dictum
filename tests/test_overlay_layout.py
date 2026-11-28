"""Геометрия виджета: компактный вдвое меньше по площади и элементы не наезжают.

Тест чисто арифметический: Tk для проверки раскладки не нужен.
"""
import pytest

from dictum.ui import overlay as ov


def test_compact_is_about_half_the_area():
    compact, normal = ov.SIZES["compact"], ov.SIZES["normal"]
    ratio = normal["width"] * normal["height"] / (compact["width"] * compact["height"])
    assert 1.9 <= ratio <= 2.1, ratio


def test_compact_is_smaller_in_both_dimensions():
    compact, normal = ov.SIZES["compact"], ov.SIZES["normal"]
    assert compact["width"] < normal["width"]
    assert compact["height"] < normal["height"]


@pytest.mark.parametrize("name", sorted(ov.SIZES))
def test_parts_fit_inside_the_pill(name):
    spec = ov.SIZES[name]
    bars_end = spec["bar_from"] + (spec["bars"] - 1) * spec["bar_step"] + spec["bar_width"]
    assert bars_end <= spec["timer_x"], f"{name}: полосы залезли на таймер"
    badge_left = spec["width"] - ov.BADGE_MARGIN - spec["badge_width"]
    assert spec["label_x"] < badge_left, f"{name}: текст начнётся под плашкой"
    assert badge_left - spec["label_x"] >= 70, f"{name}: мало места под текст"
    assert spec["timer_font"] >= 12, f"{name}: таймер нечитаем"
    assert spec["label_font"] >= 10, f"{name}: подпись нечитаема"
    assert 2 * spec["radius"] < spec["height"], f"{name}: скругление съело высоту"
    assert spec["badge_height"] < spec["height"], f"{name}: плашка выше виджета"


def test_default_size_is_compact():
    assert ov.DEFAULT_SIZE == "compact"
    assert ov.DEFAULT_SIZE in ov.SIZES
