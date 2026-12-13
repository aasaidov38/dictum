"""Тесты локальной пунктуации: пропуск размеченного, сбои, сохранность слов, крайние входы.

Настоящая модель (~850 МБ) в обычном прогоне не грузится: conftest.py подменяет
загрузчик, а здесь ставится заглушка. Проверка на живой модели — под флагом
DICTUM_TEST_REAL_PUNCT=1 (веса должны лежать в кэше HuggingFace).
"""
from __future__ import annotations

import logging
import os
import sys

import pytest

from dictum import pipeline
from dictum.cleanup import punctuate

REAL_LOAD = punctuate._load  # до подмены из conftest

RAW = ("слушай но я тут подумал и решил что отчет надо сдать не в пятницу как договаривались "
       "а в понедельник потому что в пятницу у нас встреча с заказчиком")


class StubModel:
    """Ведёт себя как модель: заглавная в начале, запятая через пять слов, точка в конце."""

    def __init__(self) -> None:
        self.calls = 0
        self.max_chunk = 0

    def punctuate_words(self, words: list[str]) -> list[str]:
        self.calls += 1
        self.max_chunk = max(self.max_chunk, len(words))
        out = []
        for i, w in enumerate(words):
            if i == 0:
                w = w[:1].upper() + w[1:]
            out.append(w + ("." if i == len(words) - 1 else "," if i % 5 == 4 else ""))
        return out


@pytest.fixture
def stub(monkeypatch):
    model = StubModel()
    monkeypatch.setattr(punctuate, "_load", lambda *, local_only=True: model)
    punctuate.reset()
    return model


def words_of(text: str) -> set[str]:
    return set(punctuate._word_key(text))  # noqa: SLF001


# --- пропуск уже размеченного ------------------------------------------------

def test_already_punctuated_is_skipped_and_model_untouched(stub):
    text = "Слушай, я тут подумал. Отчёт надо сдать в понедельник, а не в пятницу."
    r = punctuate.apply(text)
    assert r.text == text and not r.applied
    assert "размечен" in r.note
    assert stub.calls == 0


def test_unpunctuated_text_is_restored(stub):
    r = punctuate.apply(RAW)
    assert r.applied and r.text != RAW
    assert r.text[0].isupper() and r.text.endswith(".") and "," in r.text


def test_mode_off_skips(stub):
    r = punctuate.apply(RAW, "off")
    assert r.text == RAW and not r.applied and stub.calls == 0


def test_short_text_skipped(stub):
    assert punctuate.restore("позвони маме") == "позвони маме"
    assert stub.calls == 0


def test_pipeline_skips_punctuated_whisper_text(stub):
    res = pipeline.process("Привет, как дела. Всё хорошо, спасибо.", {"cleanup": {"enabled": False}})
    assert not res.punctuated and stub.calls == 0


def test_pipeline_applies_to_bare_text_and_reports_time(stub):
    res = pipeline.process(RAW, {"cleanup": {"enabled": False}})
    assert res.punctuated and stub.calls == 1
    assert res.raw == RAW  # исходная расшифровка не затёрта
    assert res.text.startswith("Слушай")
    assert "punct" in res.as_dict()["ms"]


def test_pipeline_off_in_config(stub):
    res = pipeline.process(RAW, {"cleanup": {"enabled": False, "punctuate": "off"}})
    assert not res.punctuated and stub.calls == 0


def test_default_config_is_auto():
    from dictum import config

    assert config.DEFAULT_CONFIG["cleanup"]["punctuate"] == "auto"


# --- модель недоступна -----------------------------------------------------------

def test_model_missing_returns_original_and_warns(caplog):
    # conftest уже сделал загрузчик недоступным
    with caplog.at_level(logging.WARNING, logger="dictum.punctuate"):
        r = punctuate.apply(RAW)
    assert r.text == RAW and not r.applied
    assert any(rec.levelno == logging.WARNING and "пунктуация не применена" in rec.getMessage()
               for rec in caplog.records)
    assert punctuate.restore(RAW) == RAW


def test_pipeline_survives_missing_model():
    res = pipeline.process(RAW, {"cleanup": {"enabled": False}})
    assert res.text and not res.punctuated
    assert any("пунктуация не применена" in n for n in res.notes)


def test_missing_package_gives_russian_error(monkeypatch):
    monkeypatch.setitem(sys.modules, "transformers", None)  # import -> ImportError
    with pytest.raises(punctuate.PunctuateError, match="transformers"):
        REAL_LOAD()


def test_missing_weights_gives_russian_error(monkeypatch):
    pytest.importorskip("transformers")
    monkeypatch.setattr(punctuate, "MODEL_REPO", "no-such-org/no-such-model-xyz")
    with pytest.raises(punctuate.PunctuateError, match="--download"):
        REAL_LOAD(local_only=True)


def test_failed_load_is_not_retried_every_phrase(monkeypatch):
    calls = []

    def bad(*, local_only=True):
        calls.append(1)
        raise punctuate.PunctuateError("нет весов")

    monkeypatch.setattr(punctuate, "_load", bad)
    punctuate.reset()
    punctuate.apply(RAW)
    punctuate.apply(RAW)
    assert len(calls) == 1  # вторая диктовка не грузит заново до паузы


def test_inference_crash_returns_original(monkeypatch, caplog):
    class Boom:
        def punctuate_words(self, words):
            raise RuntimeError("oom")

    monkeypatch.setattr(punctuate, "_load", lambda *, local_only=True: Boom())
    punctuate.reset()
    with caplog.at_level(logging.WARNING, logger="dictum.punctuate"):
        assert punctuate.restore(RAW) == RAW
    assert caplog.records


# --- слова не теряются ----------------------------------------------------------

def test_words_preserved(stub):
    out = punctuate.restore(RAW)
    assert words_of(out) == words_of(RAW)
    assert punctuate._word_key(out) == punctuate._word_key(RAW)  # noqa: SLF001


def test_model_that_drops_a_word_is_rejected(monkeypatch):
    class Dropper:
        def punctuate_words(self, words):
            return [w + "," for w in words[:-1]]  # слово потеряно

    monkeypatch.setattr(punctuate, "_load", lambda *, local_only=True: Dropper())
    punctuate.reset()
    assert punctuate.restore(RAW) == RAW


def test_model_that_rewrites_a_word_is_rejected(monkeypatch):
    class Liar:
        def punctuate_words(self, words):
            return ["Другое"] + words[1:]

    monkeypatch.setattr(punctuate, "_load", lambda *, local_only=True: Liar())
    punctuate.reset()
    assert punctuate.restore(RAW) == RAW


def test_existing_marks_and_capitals_not_duplicated(stub):
    out = punctuate.restore("позвони Диме, потом GitHub проверь и ещё отчёт сдай")
    assert ",," not in out and "Диме," in out and "GitHub" in out


# --- крайние входы --------------------------------------------------------------

def test_empty_and_whitespace(stub):
    assert punctuate.restore("") == ""
    assert punctuate.restore("   \n ") == "   \n "
    assert stub.calls == 0


def test_none_is_safe(stub):
    assert punctuate.restore(None) == ""  # type: ignore[arg-type]


def test_text_without_letters(stub):
    for s in ("... !!! ???", "—", "🙂 🙂 🙂 🙂"):
        assert punctuate.restore(s) == s
    assert stub.calls == 0


def test_digits_only_does_not_crash(stub):
    out = punctuate.restore("12 34 56 78")
    assert words_of(out) == {"12", "34", "56", "78"}


def test_very_long_text_is_chunked(stub):
    text = " ".join(["слово"] * 20000)
    out = punctuate.restore(text)
    assert len(out.split()) == 20000
    assert stub.max_chunk <= punctuate.CHUNK_WORDS
    assert stub.calls == 20000 // punctuate.CHUNK_WORDS


def test_very_long_single_token_does_not_crash(stub):
    out = punctuate.restore("а" * 100_000 + " да нет")
    assert len(out.split()) == 3


def test_kernels_are_off_for_every_transformers_version():
    """В сборке transformers не должен уходить в kernels: данных пакета там нет.

    До 5.27 включение читалось из USE_KERNELS, с 5.27 — из USE_HUB_KERNELS
    (по умолчанию включено). Одна переменная из двух — и пунктуация в
    собранном приложении молча пропадает.
    """
    assert os.environ.get("USE_KERNELS") == "0"
    assert os.environ.get("USE_HUB_KERNELS") == "0"


# --- живая модель (необязательно) -----------------------------------------------

@pytest.mark.skipif(os.environ.get("DICTUM_TEST_REAL_PUNCT") != "1", reason="нужны веса модели в кэше")
def test_real_model_roundtrip(monkeypatch):
    monkeypatch.setattr(punctuate, "_load", REAL_LOAD)
    punctuate.reset()
    out = punctuate.restore(RAW)
    assert punctuate._word_key(out) == punctuate._word_key(RAW)  # noqa: SLF001
    assert out.count(",") >= 3 and out[0].isupper() and out.endswith(".")
    assert punctuate.restore("дом который стоит на углу продаётся").count(",") >= 1
