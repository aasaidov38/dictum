"""Защита от галлюцинаций LLM: сверка сущностей до и после чистки.

Идея простая и дешёвая: числа, латиница и имена собственные, которые были
в сырой расшифровке, обязаны остаться в готовом тексте. Если LLM потеряла
или придумала сущность — результат отбраковывается, и мы отдаём текст,
собранный детерминированными правилами.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

NUM_RE = re.compile(r"\d+(?:[.,]\d+)*")
# Разряды через пробел: «1 000», «12 500 000» (в том числе с неразрывным и тонким пробелом).
GROUPED_NUM_RE = re.compile(r"\b\d{1,3}(?:[    ]\d{3})+\b")
LATIN_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9_.+-]{1,}\b")
CAP_RE = re.compile(r"\b([А-ЯЁ][а-яё]{2,})\b")
WORD_RE = re.compile(r"\w+")
# Перед словом начало текста или конец предложения (возможно, кавычка/тире).
SENTENCE_START_RE = re.compile(r"(?:^|[.!?…\n])[\s«\"'(—–-]*$")

# Слова, которые часто стоят с заглавной просто потому, что начинают фразу.
SENTENCE_STARTERS = {"Это", "Тогда", "Потом", "Давай", "Смотри", "Слушай", "Короче"}

# Верхняя граница роста: LLM не должна дописывать то, чего не говорили.
MAX_RATIO = 1.6
# Короткие фразы растут неизбежно («да» -> «Да.»): допускаем прибавку хотя бы в 10 знаков.
GROWTH_SLACK = 10


@dataclass
class GuardResult:
    ok: bool
    missing: list[str]
    invented: list[str]
    ratio: float
    reason: str = ""


def _numbers(text: str) -> set[str]:
    """Числа в канонической записи: «1 000» == «1000», «3,5» == «3.5»."""
    text = GROUPED_NUM_RE.sub(lambda m: re.sub(r"\D", "", m.group()), text)
    return {m.group().replace(",", ".") for m in NUM_RE.finditer(text)}


def _latin(text: str) -> set[str]:
    return {m.group().lower() for m in LATIN_RE.finditer(text)}


def _capitalized(text: str) -> set[str]:
    """Все слова с заглавной, где бы они ни стояли."""
    return {m.group(1) for m in CAP_RE.finditer(text)}


def _proper(text: str) -> set[str]:
    """Имена собственные: заглавные слова не в начале предложения.

    Whisper ставит заглавную после каждой точки, и такое слово — просто начало
    фразы. Если LLM слила два предложения, оно законно станет строчным.
    """
    return {
        m.group(1)
        for m in CAP_RE.finditer(text)
        if m.group(1) not in SENTENCE_STARTERS and not SENTENCE_START_RE.search(text[: m.start()])
    }


def _lost_yo(raw: str, cleaned: str) -> list[str]:
    """Слова с ё, которые в результате превратились в такие же слова с е.

    Слово, исчезнувшее совсем (самокоррекция), потерей не считаем: проверяем
    именно подмену формы «ещё» -> «еще».
    """
    out_words = {w for w in WORD_RE.findall(cleaned.lower())}
    lost = {
        w
        for w in WORD_RE.findall(raw.lower())
        if "ё" in w and w not in out_words and w.replace("ё", "е") in out_words
    }
    return sorted(lost)


def check(raw: str, cleaned: str, *, min_ratio: float = 0.45, max_ratio: float = MAX_RATIO) -> GuardResult:
    """Проверяет, что чистка не выкинула и не добавила сущностей."""
    if not cleaned.strip():
        return GuardResult(False, [], [], 0.0, "пустой результат")

    # Модели любят «нормализовать» ё в е. Для русского это ошибка, а не стиль.
    lost_yo = _lost_yo(raw, cleaned)
    if lost_yo:
        return GuardResult(False, lost_yo, [], 1.0, "пропала буква ё: " + ", ".join(lost_yo[:5]))

    missing: list[str] = []
    invented: list[str] = []

    raw_nums, out_nums = _numbers(raw), _numbers(cleaned)
    missing += sorted(raw_nums - out_nums)
    invented += sorted(out_nums - raw_nums)

    raw_lat, out_lat = _latin(raw), _latin(cleaned)
    missing += sorted(raw_lat - out_lat)
    invented += sorted(out_lat - raw_lat)

    # В результате имя может оказаться и в начале предложения — ищем среди всех заглавных.
    missing += sorted(_proper(raw) - _capitalized(cleaned))

    ratio = len(cleaned) / max(len(raw), 1)
    if ratio < min_ratio:
        return GuardResult(False, missing, invented, ratio, f"текст сократился до {ratio:.0%}")
    if len(cleaned) > max(len(raw) * max_ratio, len(raw) + GROWTH_SLACK):
        return GuardResult(False, missing, invented, ratio, f"текст разросся до {ratio:.0%}")

    if missing:
        return GuardResult(False, missing, invented, ratio, "потеряны сущности: " + ", ".join(missing[:5]))
    if invented:
        return GuardResult(False, missing, invented, ratio, "добавлены сущности: " + ", ".join(invented[:5]))
    return GuardResult(True, [], [], ratio)
