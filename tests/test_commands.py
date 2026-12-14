"""Голосовые команды форматирования: разбор и чистка без LLM."""
from __future__ import annotations

import copy

from dictum import config as cfg_mod
from dictum import pipeline
from dictum.cleanup import commands


def offline_cfg() -> dict:
    cfg = copy.deepcopy(cfg_mod.DEFAULT_CONFIG)
    cfg["providers"] = []
    cfg["cleanup"]["punctuate"] = "off"
    return cfg


def test_newline_inside_phrase():
    parsed = commands.split("привет с новой строки пока")
    assert [t.kind for t in parsed.tokens] == ["text", commands.NEWLINE, "text"]
    assert parsed.tokens[0].text == "привет"
    assert parsed.tokens[2].text == "пока"


def test_paragraph_standalone():
    parsed = commands.split("Новый абзац.")
    assert [t.kind for t in parsed.tokens] == [commands.PARAGRAPH]


def test_delete_word_standalone():
    parsed = commands.split("Удали последнее слово.")
    assert parsed.is_delete_only is True


def test_delete_word_at_end_is_not_standalone():
    parsed = commands.split("привет мир удали последнее слово")
    assert parsed.tokens[0].kind == "text"
    assert parsed.is_delete_only is False


def test_no_commands_keeps_text_whole():
    parsed = commands.split("обычная фраза без команд")
    assert parsed.has_commands is False
    assert parsed.tokens[0].text == "обычная фраза без команд"


def test_remove_last_word_keeps_sentence_end():
    assert commands.remove_last_word("Привет, мир.") == "Привет."
    assert commands.remove_last_word("Привет мир!") == "Привет!"
    assert commands.remove_last_word("Привет") == ""
    assert commands.remove_last_word("Привет, мир, пока.") == "Привет, мир."


def test_pipeline_newline_between_parts():
    res = pipeline.process_utterance("привет с новой строки пока", offline_cfg(), use_llm=False)
    assert res.text == "Привет\nПока"
    assert res.commands is True


def test_pipeline_paragraph_between_parts():
    res = pipeline.process_utterance("привет новый абзац пока", offline_cfg(), use_llm=False)
    assert res.text == "Привет\n\nПока"


def test_pipeline_standalone_newline():
    res = pipeline.process_utterance("с новой строки", offline_cfg(), use_llm=False)
    assert res.text == "\n"
    assert res.commands is True


def test_pipeline_inline_delete_removes_last_word():
    res = pipeline.process_utterance("привет мир удали последнее слово", offline_cfg(), use_llm=False)
    assert res.text == "Привет."
    assert res.action == ""


def test_pipeline_delete_previous_when_alone():
    res = pipeline.process_utterance("удали последнее слово", offline_cfg(), use_llm=False)
    assert res.text == ""
    assert res.action == "delete_previous"
    assert res.commands is True


def test_plain_phrase_has_no_commands_flag():
    res = pipeline.process_utterance("привет мир", offline_cfg(), use_llm=False)
    assert res.commands is False
    assert res.text == "Привет мир."
