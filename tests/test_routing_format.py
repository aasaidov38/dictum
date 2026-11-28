"""Тесты маршрутизации после правил и форматирования ответа LLM."""
from __future__ import annotations

import unittest

from dictum.cleanup import postformat, router, rules


class TestNeedsLlm(unittest.TestCase):
    def test_clean_short_phrase_skips_llm(self):
        text = "Встречу перенесли на четверг."
        self.assertFalse(router.needs_llm("встречу перенесли не на среду, а на четверг", text))

    def test_leftover_filler_asks_llm(self):
        self.assertTrue(router.needs_llm("ну вот надо сделать", "Надо сделать ну вот."))

    def test_leftover_correction_asks_llm(self):
        raw = "отчёт сдать не в пятницу а в понедельник"
        self.assertTrue(router.needs_llm(raw, "Отчёт сдать не в пятницу а в понедельник."))

    def test_long_text_asks_llm(self):
        long_text = " ".join(["слово"] * 40) + "."
        self.assertTrue(router.needs_llm(long_text, long_text))

    def test_enumeration_asks_llm(self):
        self.assertTrue(router.needs_llm("первое раз второе два", "Первое раз второе два."))


class TestPostformat(unittest.TestCase):
    def test_inline_list_becomes_lines(self):
        text = "Нужно три вещи: - проверить логи; - обновить конфиг; - перезапустить сервис."
        out = postformat.format_lists(text)
        self.assertEqual(
            out,
            "Нужно три вещи:\n- проверить логи\n- обновить конфиг\n- перезапустить сервис",
        )

    def test_single_dash_untouched(self):
        text = "Это одно действие: - проверить логи."
        self.assertEqual(postformat.format_lists(text), text)

    def test_preamble_removed(self):
        self.assertEqual(postformat.trim_preamble("Вот исправленный текст: Привет."), "Привет.")

    def test_quotes_removed(self):
        self.assertEqual(postformat.trim_preamble("«Привет.»"), "Привет.")

    def test_plain_text_untouched(self):
        self.assertEqual(postformat.polish("Просто текст."), "Просто текст.")


class TestCommas(unittest.TestCase):
    def test_comma_before_that(self):
        self.assertIn("сказать, что", rules.clean("я хотел сказать что задача закрыта"))

    def test_comma_before_chtoby(self):
        self.assertIn("Надо, чтобы", rules.clean("надо чтобы ты пришёл пораньше"))

    def test_potomu_chto_stays_whole(self):
        out = rules.clean("отчёт не сдали потому что не было данных")
        self.assertIn("потому что", out)
        self.assertNotIn("потому, что", out)

    def test_no_comma_inside_chto_to(self):
        self.assertEqual(rules.clean("что-то пошло не так"), "Что-то пошло не так.")

    def test_existing_comma_not_doubled(self):
        out = rules.clean("сказать, что уже поздно")
        self.assertEqual(out.count(","), 1)

    def test_relative_clause_goes_to_llm(self):
        raw = "дом который стоит на углу продаётся"
        self.assertTrue(router.needs_llm(raw, rules.clean(raw)))


class TestRulesStillStable(unittest.TestCase):
    def test_clean_idempotent_on_correction(self):
        once = rules.clean("позвони Диме в среду, нет, в четверг")
        twice = rules.clean(once)
        self.assertEqual(once, twice)


if __name__ == "__main__":
    unittest.main()
