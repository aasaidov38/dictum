"""Офлайн-сборка перечисления в пункты списка.

Зачем. Распознаватель отдаёт перечисление одной фразой, а правила (`rules.py`)
лишь расставляют тире: «Надо сделать три вещи. Первое — проверить логи. Второе —
обновить конфиг». Для вставки в поле это неудобно, а LLM доступна не всегда:
офлайн, нет ключа, экономия квоты. Модуль детерминированно собирает из такой
фразы список, ничего не додумывая: все слова, латиница и числа остаются.

Работает только со стандартной библиотекой и никогда не бросает исключений:
диктовка важнее красоты списка.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# --- порядковые слова -----------------------------------------------------

# Числительные-наречия: «первое», «второе», … Хвост до двадцатого нужен, чтобы
# одиннадцатый пункт не приклеивался к десятому: тогда max_items честно
# отказывается от простыни.
_ORDINAL_WORDS: dict[str, int] = {
    "первое": 1,
    "второе": 2,
    "третье": 3,
    "четвёртое": 4,
    "четвертое": 4,
    "пятое": 5,
    "шестое": 6,
    "седьмое": 7,
    "восьмое": 8,
    "девятое": 9,
    "десятое": 10,
    "одиннадцатое": 11,
    "двенадцатое": 12,
    "тринадцатое": 13,
    "четырнадцатое": 14,
    "пятнадцатое": 15,
    "шестнадцатое": 16,
    "семнадцатое": 17,
    "восемнадцатое": 18,
    "девятнадцатое": 19,
    "двадцатое": 20,
}

# Наречия: «во-первых», «во-вторых», «в-третьих» (и дефис, и пробел).
_ADVERB_FORMS: dict[str, int] = {
    "первых": 1,
    "вторых": 2,
    "третьих": 3,
    "четвёртых": 4,
    "четвертых": 4,
    "пятых": 5,
    "шестых": 6,
    "седьмых": 7,
    "восьмых": 8,
    "девятых": 9,
    "десятых": 10,
}


def _alt(words: dict[str, int]) -> str:
    """Регулярка-альтернатива из ключей словаря: длинные слова первыми."""
    return "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))


# Связка перед порядковым словом: «и третье», «а второе». Попадает в маркер,
# поэтому в пункт не уходит и не остаётся висеть в конце предыдущего.
_CONNECT = r"(?:(?<![\w])(?:и|а|или)[ \t]+)?"

# Конец маркера: «первое,», «первое — », «первое: ». Тире и запятая — часть
# разделителя, а не пункта.
_SEPARATOR = re.compile(r"[ \t]*(?:[,;:—–-]+[ \t]*)?")

# «1)», «2)» — числа до двух знаков. Точка тоже принимается, но только когда
# за ней пробел или конец текста, иначе пострадает «2.4.1».
_NUM_MARKER = re.compile(
    _CONNECT + r"(?<![\w.,])(?P<ord>\d{1,2})(?:\)|\.(?=[ \t]|$))[ \t]*"
)
_ADV_MARKER = re.compile(
    _CONNECT + r"(?<![\w-])(?:во|в)(?:[ \t]*-[ \t]*|[ \t]+)(?P<ord>"
    + _alt(_ADVERB_FORMS) + r")(?![\w-])",
    re.IGNORECASE,
)
_WORD_MARKER = re.compile(
    _CONNECT + r"(?<![\w-])(?P<ord>" + _alt(_ORDINAL_WORDS) + r")(?![\w-])",
    re.IGNORECASE,
)

# Уже готовый список повторно не разбираем: идемпотентность и защита от того,
# что внутри пунктов встретятся сами порядковые слова.
_BULLET_LINE = re.compile(r"(?m)^[ \t]*[-—–•*][ \t]+\S")

_WS = re.compile(r"\s+")
# Хвост пункта: остатки разделителя и знаков.
_TRAIL_PUNCT = re.compile(r"[ \t,.;:!?…—–-]+$")
# Связка «и», повисшая в конце пункта, если её не съел маркер следующего.
_TRAIL_CONNECT = re.compile(r"(?<=\s)(?:и|а|или)$", re.IGNORECASE)
# Остатки разделителя в начале пункта: «Первое. Проверить логи» — точка после
# порядкового слова разделителем не считается, но в пункт попадать не должна.
# Скобки тоже здесь: «первое) открыть файл» — маркер словесный, а «)» осталась.
_LEAD_PUNCT = re.compile(r"^[.,;:!?…—–)\]}]+[ \t]*")

# Служебные слова, из которых не может состоять вводная фраза.
_INTRO_TRIM = " \t\r\n,.;:!?…—–-«»\"'()[]"
_INTRO_EMPTY = {"и", "а", "или"}


@dataclass(frozen=True)
class _Marker:
    """Найденное порядковое слово: номер пункта и границы в тексте."""

    order: int
    start: int
    end: int


# --- поиск маркеров -------------------------------------------------------


def _find_markers(text: str) -> list[_Marker]:
    """Все порядковые маркеры по возрастанию позиции, без перекрытий."""
    found: list[_Marker] = []
    for match in _NUM_MARKER.finditer(text):
        found.append(_Marker(int(match.group("ord")), match.start(), match.end()))
    for match in _ADV_MARKER.finditer(text):
        found.append(_Marker(_ADVERB_FORMS[match.group("ord").lower()],
                             match.start(), match.end()))
    for match in _WORD_MARKER.finditer(text):
        found.append(_Marker(_ORDINAL_WORDS[match.group("ord").lower()],
                             match.start(), match.end()))
    found.sort(key=lambda marker: (marker.start, marker.end))

    result: list[_Marker] = []
    for marker in found:
        # Разделитель после порядкового слова — часть маркера, а не пункта.
        end = _SEPARATOR.match(text, marker.end).end()
        candidate = _Marker(marker.order, marker.start, end)
        if result and candidate.start < result[-1].end:
            continue  # перекрытие шаблонов — оставляем более ранний маркер
        result.append(candidate)
    return result


# --- чистка пунктов -------------------------------------------------------


def _clean_item(raw: str) -> str:
    """Убирает разделители по краям и повисшую связку, сохраняя текст пункта."""
    text = _WS.sub(" ", raw).strip()
    text = _LEAD_PUNCT.sub("", text)
    while True:
        shorter = _TRAIL_PUNCT.sub("", text)
        shorter = _TRAIL_CONNECT.sub("", shorter).rstrip()
        if shorter == text:
            break
        text = shorter
    return text.strip()


def _first_word(text: str) -> tuple[int, str] | None:
    """Позиция и слово первого буквенного слова (цифры и кавычки пропускаем)."""
    for index, char in enumerate(text):
        if char.isalpha():
            end = index
            while end < len(text) and (text[end].isalpha() or text[end] in "-'’"):
                end += 1
            return index, text[index:end]
    return None


def _keep_capital(word: str) -> bool:
    """Регистр значим: латиница, аббревиатура или смешанный регистр."""
    if any(char.isascii() and char.isalpha() for char in word):
        return True
    if len(word) > 1 and word.isupper():
        return True
    return any(char.isupper() for char in word[1:])


def _lowercase_lead(text: str) -> str:
    """Первая буква пункта строчная, кроме латиницы и аббревиатур."""
    found = _first_word(text)
    if found is None:
        return text
    index, word = found
    if _keep_capital(word):
        return text
    char = text[index]
    if not char.isupper():
        return text
    return text[:index] + char.lower() + text[index + 1:]


def _capitalize_lead(text: str) -> str:
    """Заглавная первая буква вводной фразы, если её там нет.

    Заглавную ставим только в начало фразы: «3 вещи первое …» должно остаться
    «3 вещи:», а не превратиться в «3 Вещи:».
    """
    for index, char in enumerate(text):
        if char in " \t«\"'([{":
            continue
        if char.isalpha():
            if char.islower():
                return text[:index] + char.upper() + text[index + 1:]
            return text
        return text  # фраза начинается с цифры или знака — регистр не трогаем
    return text


def _clean_intro(raw: str) -> str:
    """Вводная фраза одной строкой, с двоеточием; пустая — пустая строка."""
    text = _WS.sub(" ", raw).strip().strip(_INTRO_TRIM)
    if not text or text.lower() in _INTRO_EMPTY:
        return ""
    return _capitalize_lead(text) + ":"


def _split(text: str) -> tuple[str, list[str]] | None:
    """Делит текст на вводную фразу и пункты. None — перечисления нет."""
    markers = _find_markers(text)
    if not markers:
        return None
    # Порядковые должны идти по возрастанию: иначе это не список, а совпадение
    # слов в обычном тексте («третье место» раньше «первого»).
    orders = [marker.order for marker in markers]
    if any(current <= previous for previous, current in zip(orders, orders[1:])):
        return None

    intro = text[:markers[0].start]
    items: list[str] = []
    for index, marker in enumerate(markers):
        stop = markers[index + 1].start if index + 1 < len(markers) else len(text)
        item = _clean_item(text[marker.end:stop])
        if item:  # «первое — , второе — …»: пустой пункт пропускаем
            items.append(item)
    return intro, items


def _is_ready_list(text: str) -> bool:
    """Текст уже размечен как список — второй раз не трогаем."""
    return len(_BULLET_LINE.findall(text)) >= 2


def _as_int(value: object, default: int) -> int:
    """Терпимое приведение параметра к int: мусор даёт значение по умолчанию."""
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError):
        return default


# --- публичный API --------------------------------------------------------


def structure(text: str, *, min_items: int = 3, max_items: int = 10) -> tuple[str, bool]:
    """Превращает перечисление в списке из одного абзаца в пункты.

    Возвращает (новый_текст, изменено). Если перечисления нет или пунктов
    меньше min_items — возвращает исходный текст и False. Никогда не бросает.
    """
    original = text if isinstance(text, str) else ""
    if not isinstance(text, str) or not text.strip():
        return original, False

    low = _as_int(min_items, 3)
    high = _as_int(max_items, 10)
    if low < 1 or high < 1 or high < low:
        return original, False

    try:
        if _is_ready_list(text):
            return original, False
        split = _split(text)
        if split is None:
            return original, False
        intro_raw, items = split
        if len(items) < low or len(items) > high:
            return original, False

        intro = _clean_intro(intro_raw)
        lines: list[str] = [intro] if intro else []
        for index, item in enumerate(items):
            body = _lowercase_lead(item)
            end = "." if index == len(items) - 1 else ";"
            lines.append(f"- {body}{end}")
        return "\n".join(lines), True
    except Exception:  # noqa: BLE001 — договор: диктовка важнее списка
        return original, False


def is_enumerated(text: str) -> bool:
    """Есть ли в тексте признаки перечисления минимум из трёх пунктов."""
    if not isinstance(text, str) or not text.strip():
        return False
    try:
        if _is_ready_list(text):
            return False
        split = _split(text)
        return split is not None and len(split[1]) >= 3
    except Exception:  # noqa: BLE001 — предикат не должен ломать вызывающий код
        return False
