"""Голосовые команды форматирования.

Команда может быть отдельной фразой («новый абзац») или стоять в конце
фразы («привет, с новой строки, как дела»). Разбор идёт по сырой расшифровке:
после чистки правилами слова команды уже не отличить от обычного текста.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

NEWLINE = "newline"
PARAGRAPH = "paragraph"
DELETE_WORD = "delete_word"

_COMMANDS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (NEWLINE, re.compile(
        r"(?i)(?<!\w)(?:с\s+новой\s+стро(?:ки|чки)|новая\s+стро(?:ка|чка)|"
        r"перенос\s+строки|перевод\s+строки)(?!\w)"
    )),
    (PARAGRAPH, re.compile(
        r"(?i)(?<!\w)(?:новый\s+абзац|с\s+нового\s+абзаца|новый\s+параграф|"
        r"с\s+нового\s+параграфа)(?!\w)"
    )),
    (DELETE_WORD, re.compile(
        r"(?i)(?<!\w)(?:удали|убери|удалить|стереть)\s+(?:пожалуйста\s+)?"
        r"последнее\s+слово(?!\w)"
    )),
)

_EDGE_BEFORE = " \t\r\n,;:—–-"
_EDGE_AFTER = " \t\r\n,;:—–-.!?…"


def _text_before(chunk: str) -> str:
    """Текст перед командой: его знак конца предложения — часть текста."""
    return chunk.strip(_EDGE_BEFORE)


def _text_after(chunk: str) -> str:
    """Текст после команды: точка сразу за командой принадлежит ей."""
    chunk = chunk.strip(" \t\r\n").lstrip(_EDGE_AFTER)
    return chunk.strip(_EDGE_BEFORE)


@dataclass(frozen=True)
class Token:
    kind: str  # "text" | NEWLINE | PARAGRAPH | DELETE_WORD
    text: str = ""

    @property
    def is_command(self) -> bool:
        return self.kind != "text"


@dataclass
class Parsed:
    tokens: list[Token]

    @property
    def has_commands(self) -> bool:
        return any(t.is_command for t in self.tokens)

    @property
    def is_delete_only(self) -> bool:
        """Фраза целиком — «удали последнее слово» без другого текста."""
        text = any(t.kind == "text" and t.text.strip() for t in self.tokens)
        commands = [t.kind for t in self.tokens if t.is_command]
        return not text and bool(commands) and all(k == DELETE_WORD for k in commands)


def split(text: str) -> Parsed:
    """Делит расшифровку на текстовые куски и команды разметки."""
    text = text or ""
    if not text:
        return Parsed([])
    matches: list[tuple[int, int, str]] = []
    for kind, rx in _COMMANDS:
        for m in rx.finditer(text):
            matches.append((m.start(), m.end(), kind))
    if not matches:
        return Parsed([Token("text", text)])

    matches.sort()
    tokens: list[Token] = []
    pos = 0
    for start, end, kind in matches:
        if start < pos:
            continue
        if start > pos:
            chunk = _text_before(text[pos:start]) if pos == 0 else _text_after(text[pos:start])
            if chunk:
                tokens.append(Token("text", chunk))
        tokens.append(Token(kind))
        pos = end
    if pos < len(text):
        chunk = _text_after(text[pos:])
        if chunk:
            tokens.append(Token("text", chunk))
    return Parsed(tokens)


def remove_last_word(text: str) -> str:
    """Убирает последнее слово, сохраняя знак конца предложения.

    «Привет, мир.» -> «Привет.»; одно слово -> пустая строка.
    """
    s = (text or "").rstrip()
    if not s:
        return ""
    tail = ""
    m = re.search(r"[.!?…]+$", s)
    if m:
        tail = m.group(0)
        s = s[: m.start()]
    s = s.rstrip(_EDGE_BEFORE)
    words = s.split()
    if not words:
        return ""
    words.pop()
    result = " ".join(words).rstrip(_EDGE_BEFORE)
    if not result:
        return ""
    if tail and not re.search(r"[.!?…]$", result):
        result += tail[-1] if len(tail) == 1 else "."
    return result
