"""Приведение ответа LLM к аккуратному виду.

Модели любят вернуть список одной строкой: «Нужно три вещи: - раз; - два».
Для вставки в поле это нечитаемо, поэтому разбиваем на настоящие строки.
"""
from __future__ import annotations

import re


def format_lists(text: str) -> str:
    """«заголовок: - а; - б; - в» -> заголовок и пункты с новой строки."""
    if text.count(" - ") < 2:
        return text
    head, sep, tail = text.partition(":")
    if not sep:
        return text
    items = [x.strip(" .;,") for x in re.split(r"\s*-\s+", tail)]
    items = [x for x in items if x]
    if len(items) < 2:
        return text
    return head.rstrip() + ":\n" + "\n".join(f"- {i}" for i in items)


def trim_preamble(text: str) -> str:
    """Убирает вежливые преамбулы модели: «Вот исправленный текст:» и кавычки-обёртки."""
    cleaned = text.strip()
    cleaned = re.sub(
        r"(?is)^(?:вот|конечно|разумеется)[^\n:]{0,60}:\s*", "", cleaned
    )
    if len(cleaned) > 2 and cleaned[0] in "«\"'" and cleaned[-1] == {"«": "»", '"': '"', "'": "'"}[cleaned[0]]:
        cleaned = cleaned[1:-1].strip()
    return cleaned


def polish(text: str) -> str:
    return format_lists(trim_preamble(text))
