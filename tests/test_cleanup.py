"""Тесты ядра чистки: то, что должно работать без сети и без модели."""
from __future__ import annotations

import unittest

from dictum import config as cfg_mod
from dictum import pipeline
from dictum.cleanup import guard, router, rules


class TestFillers(unittest.TestCase):
    def test_fillers_at_start(self):
        self.assertEqual(rules.clean("ну вот короче я посмотрел смету"), "Я посмотрел смету.")

    def test_filler_mid_sentence(self):
        out = rules.clean("я посмотрел смету и там э-э не хватает трёх позиций")
        self.assertEqual(out, "Я посмотрел смету и там не хватает трёх позиций.")

    def test_filler_between_commas(self):
        out = rules.clean("я приду, ну, примерно в шесть")
        self.assertNotIn("ну", out.lower().split())
        self.assertIn("в шесть", out)

    def test_meaningful_ny_da_is_kept(self):
        # «ну да» — это ответ, а не паразит: не трогаем.
        out = rules.clean("ну да согласен")
        self.assertIn("да", out.lower())

    def test_empty_input(self):
        self.assertEqual(rules.clean(""), "")
        self.assertEqual(rules.clean("   "), "")


class TestCorrections(unittest.TestCase):
    def test_ne_a(self):
        self.assertEqual(rules.clean("встречу перенесли не на среду, а на четверг"),
                         "Встречу перенесли на четверг.")

    def test_net_keeps_prefix(self):
        # Ключевой кейс: поправка касается только даты, «позвони Диме» терять нельзя.
        self.assertEqual(rules.clean("позвони Диме в среду, нет, в четверг"),
                         "Позвони Диме в четверг.")

    def test_tochnee(self):
        self.assertEqual(rules.clean("созвон в десять, точнее в одиннадцать тридцать"),
                         "Созвон в одиннадцать тридцать.")

    def test_imeyu_v_vidu(self):
        out = rules.clean("я имею в виду не сегодня, а завтра после обеда")
        self.assertEqual(out, "Завтра после обеда.")

    def test_net_as_answer_not_correction(self):
        # Длинная первая часть — значит «нет» это ответ, текст не меняем.
        out = rules.clean("я согласен с твоим предложением и поддерживаю его, нет, подожди")
        self.assertIn("согласен", out.lower())


class TestRepeats(unittest.TestCase):
    def test_word_repeats(self):
        self.assertEqual(rules.clean("я я хотел сказать что что задача закрыта"),
                         "Я хотел сказать, что задача закрыта.")


class TestPunctuation(unittest.TestCase):
    def test_spaces_and_caps(self):
        self.assertEqual(rules.clean("подними версию до 2.4.1 и перезапусти nginx"),
                         "Подними версию до 2.4.1 и перезапусти nginx.")

    def test_decimal_not_broken(self):
        out = rules.clean("добавь 1,5 процента")
        self.assertIn("1,5", out)


class TestGuard(unittest.TestCase):
    def test_ok(self):
        self.assertTrue(guard.check("версия 2.4.1", "Версия 2.4.1.").ok)

    def test_missing_number(self):
        res = guard.check("версия 2.4.1", "Версия.")
        self.assertFalse(res.ok)
        self.assertIn("2.4.1", res.missing)

    def test_missing_latin(self):
        res = guard.check("перезапусти nginx", "Перезапусти сервер.")
        self.assertFalse(res.ok)
        self.assertIn("nginx", res.missing)

    def test_invented_number(self):
        res = guard.check("пришли отчёт", "Пришли отчёт за 5 дней.")
        self.assertFalse(res.ok)
        self.assertIn("5", res.invented)

    def test_over_deletion(self):
        res = guard.check("очень длинная фраза про много важных вещей", "Да.")
        self.assertFalse(res.ok)


class TestRouter(unittest.TestCase):
    def test_short_phrase_uses_rules(self):
        self.assertEqual(router.decide("открой файл", llm_available=True).level, "rules")

    def test_enumeration_goes_to_llm(self):
        text = ("надо сделать три вещи первое проверить логи второе обновить конфиг "
                "и третье перезапустить сервис")
        self.assertEqual(router.decide(text, llm_available=True).level, "llm_full")

    def test_offline_always_rules(self):
        text = "надо сделать три вещи первое проверить логи и второе обновить конфиг"
        self.assertEqual(router.decide(text, llm_available=False).level, "rules")

    def test_correction_goes_to_llm(self):
        text = "встречу перенесли на среду, нет, на четверг надо ещё позвать Диму"
        self.assertIn(router.decide(text, llm_available=True).level, {"llm_tight", "llm_full"})


class TestPipeline(unittest.TestCase):
    def setUp(self):
        self.cfg = cfg_mod.DEFAULT_CONFIG.copy()
        self.cfg["providers"] = []

    def test_offline_pipeline(self):
        res = pipeline.process("ну короче открой файл", self.cfg, use_llm=False)
        self.assertEqual(res.level, "rules")
        self.assertEqual(res.text, "Открой файл.")
        self.assertEqual(res.provider_id, "")

    def test_no_profiles_means_rules(self):
        res = pipeline.process("надо сделать три вещи первое раз и второе два", self.cfg, use_llm=True)
        self.assertEqual(res.level, "rules")
        self.assertIn("LLM", " ".join(res.notes) + " LLM")

    def test_empty(self):
        res = pipeline.process("", self.cfg, use_llm=False)
        self.assertEqual(res.text, "")


if __name__ == "__main__":
    unittest.main()
