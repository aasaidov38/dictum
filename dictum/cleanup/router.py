"""Маршрутизация: какому уровню доверить конкретную диктовку.

Смысл — не звать LLM там, где хватает правил. Это и деньги, и задержка.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# «потом» и «затем» убраны: в обычной речи это связки («потом позвоню»), а не
# признак списка, и они гнали короткие фразы к LLM без нужды.
ENUM_MARKERS = re.compile(
    r"(?i)\b(во[\s-]первых|во[\s-]вторых|в[\s-]третьих|первое|второе|третье|"
    r"и ещё|а ещё|следующее|три вещи|две вещи|несколько пунктов)\b"
)
CORRECTION_MARKERS = re.compile(
    r"(?i)\b(?:нет\s*,|ой\b|вернее|точнее|имею в виду|имел в виду|забудь|отмена)"
)
# Оговорка без запятой и без маркера: «не в пятницу как договаривались а в понедельник».
BARE_CORRECTION = re.compile(r"(?i)\bне\s+[^,.!?;:]{1,45}?\s+а\s+(?!и\b)")
RELATIVE_CLAUSE = re.compile(r"(?i)\bкотор(ый|ая|ое|ые|ых|ым|ой)\b")
FILLERS_MARKERS = re.compile(r"(?i)\b(ну|вот|как бы|типа|короче|это самое|значит)\b")

# Распознаватели вроде Whisper сами ставят точки и заглавные. Если текст уже
# размечен, половина поводов звать LLM отпадает — и задержка падает с секунд
# до миллисекунд. GigaAM, наоборот, отдаёт голые слова.
# Знак конца предложения — только перед пробелом или в конце текста: «3.5» и
# «example.com» точкой-разделителем не считаются.
SENTENCE_END = re.compile(r"[.!?…](?=\s|$)")
CAPITAL = re.compile(r"(?:^|[.!?…]\s+)[А-ЯЁA-Z]")
SENTENCE_SPLIT = re.compile(r"(?<=[.!?…])\s+")


def looks_punctuated(text: str) -> bool:
    """Текст уже размечен распознавателем: знак конца, заглавная и признак структуры.

    Одной точки в конце и заглавной первой буквы мало: «Дом который стоит на
    углу продаётся.» тоже так выглядит, а запятых в нём нет. Поэтому нужна
    ещё хотя бы одна запятая или второе предложение.
    """
    if not (SENTENCE_END.search(text) and CAPITAL.search(text)):
        return False
    sentences = [s for s in SENTENCE_SPLIT.split(text.strip()) if s]
    return "," in text or len(sentences) >= 2


@dataclass
class Decision:
    level: str  # "rules" | "llm_tight" | "llm_full"
    reason: str
    words: int
    fillers: int
    corrections: int  # только явные маркеры: от них зависит ослабление порога guard
    enumeration: bool
    bare_correction: bool = False  # возможная оговорка без маркера: маршрут к LLM, но порог не ослабляем


def needs_llm(raw: str, rules_text: str) -> bool:
    """Нужна ли LLM после правил. Если правила уже всё разрешили — не зовём.

    Это главный рычаг и по деньгам, и по задержке: короткая чистая фраза
    обрабатывается за миллисекунды вместо полутора секунд.
    """
    text = rules_text
    words = len(re.findall(r"[\w-]+", text))
    punctuated = looks_punctuated(raw)

    if words > 35:
        return True
    if CORRECTION_MARKERS.search(text) or BARE_CORRECTION.search(text):
        return True
    if len(FILLERS_MARKERS.findall(text)) >= 2:
        return True
    # Придаточное с «который» требует закрывающей запятой — но только если её
    # ещё нет: распознаватель мог расставить знаки сам.
    if RELATIVE_CLAUSE.search(text) and not punctuated:
        return True
    # Перечисление без знаков — это не пунктуация, а разбивка на предложения:
    # такое под силу только модели.
    if ENUM_MARKERS.search(text) and (not punctuated or words > 25):
        return True
    return False


def decide(raw: str, *, llm_available: bool = True) -> Decision:
    words = len(re.findall(r"[\w-]+", raw))
    fillers = len(FILLERS_MARKERS.findall(raw))
    # Противопоставление «не X а Y» без запятой может быть и оговоркой, и
    # обычной речью. В corrections его не считаем: иначе pipeline ослабит guard
    # до 0,2 и LLM сможет выбросить 80% текста.
    corrections = len(CORRECTION_MARKERS.findall(raw))
    bare = bool(BARE_CORRECTION.search(raw))
    enumeration = bool(ENUM_MARKERS.search(raw))
    punctuated = looks_punctuated(raw)

    def make(level: str, reason: str) -> Decision:
        return Decision(level, reason, words, fillers, corrections, enumeration, bare)

    if not llm_available:
        return make("rules", "LLM недоступна (офлайн/нет ключа)")

    if corrections:
        return make("llm_tight", "есть оговорка — нужен смысл фразы")

    if bare:
        return make("llm_tight", "возможная оговорка «не … а …» — нужен смысл фразы")

    if RELATIVE_CLAUSE.search(raw) and not punctuated:
        return make("llm_tight", "придаточное с «который» — нужна запятая")

    if words <= 10:
        return make("rules", "короткая фраза — правил достаточно")

    if words > 35 or (enumeration and (not punctuated or words > 25)):
        return make("llm_full", "длинный текст или перечисление — нужна структура")

    if fillers >= 2:
        return make("llm_tight", "много слов-паразитов")

    return make("rules", "чистая речь, правил достаточно")
