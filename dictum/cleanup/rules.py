"""Уровень 0 каскада: детерминированная чистка расшифровки.

Работает без сети и без модели, занимает единицы миллисекунд.
Правило безопасности: при сомнении текст НЕ трогаем — спорные случаи
оставляем уровню 1/2 (микро-модель или LLM), где есть контекст фразы.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# --- словари -------------------------------------------------------------

# Не несут смысла ни в каком контексте — удаляем всегда.
FILLERS_ALWAYS: tuple[str, ...] = (
    "как бы",
    "это самое",
    "так сказать",
    "типа того",
    "в общем-то",
    "собственно говоря",
    "короче говоря",
    "так вот",
    "вот так вот",
    "как говорится",
    "как его",
    "как её",
    "ёлки-палки",
    "ё-моё",
    "эээ",
    "ээээ",
    "ээ",
    "э-э",
    "э-э-э",
    "эм",
    "ммм",
    "мммм",
    "мм",
    "м-м",
    "м-м-м",
)

# Значимы в середине фразы («ну да», «вот этот»), поэтому удаляем только
# в начале предложения или между запятыми.
FILLERS_EDGE: tuple[str, ...] = (
    "ну",
    "вот",
    "значит",
    "короче",
    "типа",
    "собственно",
    "в принципе",
    "в общем",
    "блин",
)


def _alt(words: tuple[str, ...]) -> str:
    return "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))


_ALWAYS_RE = re.compile(rf"(?<![\w-])(?:{_alt(FILLERS_ALWAYS)})(?![\w-])", re.IGNORECASE)
_EDGE_RE = _alt(FILLERS_EDGE)
_EDGE_START_RE = re.compile(rf"^\s*(?:(?:{_EDGE_RE})(?![\w-])\s*,?\s*)+", re.IGNORECASE)
_EDGE_MID_RE = re.compile(rf",\s*(?:{_EDGE_RE})\s*,(?=\s|$)", re.IGNORECASE)
_EDGE_AFTER_COMMA_RE = re.compile(rf",\s*(?:{_EDGE_RE})\s+(?=[А-Яа-яЁё])", re.IGNORECASE)

# --- самокоррекции -------------------------------------------------------

# «не в среду, а в четверг» -> «в четверг»
_CORR_NE_A = re.compile(
    r"(?<![\w])не\s+([^,.!?;:]{2,45}?)\s*,\s*а\s+(?!не\b)([^,.!?;:]{2,60}?)(?=[,.!?;:]|$)",
    re.IGNORECASE,
)

# «в среду, нет, в четверг» -> «в четверг»
_CORR_NET = re.compile(
    r"([^,.!?;:]{2,40}?)\s*,\s*(?:нет|ой)\s*,\s*([^,.!?;:]{2,60}?)(?=[,.!?;:]|$)",
    re.IGNORECASE,
)

# «в среду, точнее в четверг» -> «в четверг»
_CORR_TOCHNEE = re.compile(
    r"([^,.!?;:]{2,40}?)\s*,\s*(?:а\s+)?(?:вернее|точнее)\s*,?\s*([^,.!?;:]{2,60}?)(?=[,.!?;:]|$)",
    re.IGNORECASE,
)

# «в среду, я имею в виду в четверг» -> «в четверг»
_CORR_IMEYU = re.compile(
    r"([^,.!?;:]{0,40}?)\s*,?\s*я\s+име[юл]\s+в\s+виду\s+([^,.!?;:]{2,60}?)(?=[,.!?;:]|$)",
    re.IGNORECASE,
)

# --- повторы -------------------------------------------------------------

_WORD_REPEAT = re.compile(r"\b([А-Яа-яЁёA-Za-z0-9]+(?:-[А-Яа-яЁёA-Za-z0-9]+)?)(\s+\1\b)+", re.IGNORECASE)
_PHRASE_REPEAT = re.compile(
    r"\b((?:[А-Яа-яЁё\w-]+\s+){1,4}[А-Яа-яЁё\w-]+)\s*[,—–-]?\s*\1\b",
    re.IGNORECASE,
)

# --- пунктуация: запятая перед союзом -------------------------------------

# «я хотел сказать что задача закрыта» -> «сказать, что задача закрыта».
# Если запятая уже стоит, предыдущий символ — не буква, правило не срабатывает.
_CONJ = r"(?:что|чтобы|который|которая|которое|которые|которых|которым|которой)"
# «потому что» и «так что» — цельные союзы: запятая перед ними, а не внутри.
_COMMA_BEFORE_CONJ = re.compile(
    rf"(?<=[А-Яа-яЁё])\s+(?<!потому )(?<!так )({_CONJ})\s+", re.IGNORECASE
)
# «... , потому что» — запятая ставится перед «потому».
_COMMA_BEFORE_POTOMU = re.compile(r"(?<=[А-Яа-яЁё])\s+(потому что)\s+", re.IGNORECASE)

# Перечисление в начале предложения: «Первое, проверить логи» -> «Первое — проверить логи».
# Точка с запятой или тире после порядкового слова — норма, а запятая — ошибка.
_ENUM_ORDINAL = (
    r"(?:во-первых|во-вторых|в-третьих|в-четвёртых|"
    r"первое|второе|третье|четвёртое|пятое)"
)
_ENUM_DASH = re.compile(
    rf"(?i)(^|[.!?…]\s+)((?:и\s+)?{_ENUM_ORDINAL})\s*[,:]\s*"
)
# После модели пунктуации запятой после порядкового слова может не остаться:
# «Первое проверить логи. Второе обновить конфиг». Тире ставим только если в
# тексте действительно перечисление — два и более порядковых слова в начале
# предложений, иначе пострадает «Первое впечатление было хорошим».
_ENUM_AT_START = re.compile(
    rf"(?i)(?:^|[.!?…]\s+)(?:и\s+)?{_ENUM_ORDINAL}\b"
)
_ENUM_DASH_PLAIN = re.compile(
    rf"(?i)(^|[.!?…]\s+)((?:и\s+)?{_ENUM_ORDINAL})\s+(?!—)"
)
# Распознаватель часто разделяет пункты запятыми: «три вещи, первое, проверить
# логи, второе, обновить конфиг». Режем перед порядковым словом на предложения,
# а тире поставит правило выше.
_ENUM_SPLIT = re.compile(
    rf"(?i),\s*((?:и\s+)?{_ENUM_ORDINAL})(?=\s*,|\s+(?!что\b|как\b|когда\b|котор\w*\b|если\b|чтобы\b))"
)


@dataclass
class CleanStats:
    """Что именно убрали — показывается в UI и пишется в лог для отладки."""

    removed_corrections: int = 0
    removed_repeats: int = 0
    removed_fillers: int = 0
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "removed_corrections": self.removed_corrections,
            "removed_repeats": self.removed_repeats,
            "removed_fillers": self.removed_fillers,
            "notes": list(self.notes),
        }


def _words(text: str) -> int:
    return len(re.findall(r"[\w-]+", text))


def _merge_correction(before: str, after: str) -> str:
    """Заменяет только исправленный кусок, а не всю фразу.

    «позвони Диме в среду» + «в четверг» -> «позвони Диме в четверг»,
    а не «в четверг». Ищем последнее вхождение первого слова поправки
    в исходный фрагмент — от него и режем.
    """
    bw, aw = before.split(), after.split()
    if not aw:
        return before
    head = aw[0].lower().strip(".,;:!?")
    for i in range(len(bw) - 1, -1, -1):
        if bw[i].lower().strip(".,;:!?") == head:
            return " ".join(bw[:i] + aw)
    return after


def _fix_ne_a(m: re.Match[str]) -> str:
    first, second = m.group(1).strip(), m.group(2).strip()
    # «не только X, а и Y» — не самокоррекция, а усиление.
    if first.lower().startswith("только"):
        return m.group(0)
    return _merge_correction(first, second)


def _fix_net(m: re.Match[str]) -> str:
    before, after = m.group(1).strip(), m.group(2).strip()
    # «Согласен? Нет, не согласен» — здесь «нет» это ответ, а не поправка.
    if _words(before) > 4:
        return m.group(0)
    return _merge_correction(before, after)


def _fix_tochnee(m: re.Match[str]) -> str:
    before, after = m.group(1).strip(), m.group(2).strip()
    if not after:
        return m.group(0)
    return _merge_correction(before, after)


def _fix_imeyu(m: re.Match[str]) -> str:
    before, after = m.group(1).strip(), m.group(2).strip()
    # «я имею в виду, что...» — это пояснение, а не замена.
    if not after or after.lower().startswith(("что", "как", "чтобы")):
        return m.group(0)
    return _merge_correction(before, after)


def _demoji_and_space(text: str) -> str:
    text = text.replace("\u00a0", " ")
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text.strip()


def _tidy_punct(text: str) -> str:
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)
    # пробел после запятой/точки с запятой, но не в десятичных числах («1,5»)
    text = re.sub(r"([,;:])(?=[^\s\d])", r"\1 ", text)
    text = re.sub(r"([.!?])(?=[^\s\d])", r"\1 ", text)
    text = re.sub(r"\(\s+", "(", text)
    text = re.sub(r"\s+\)", ")", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text.strip(" ,;")


def _capitalize_sentences(text: str) -> str:
    if not text:
        return text
    out: list[str] = []
    for chunk in re.split(r"(?<=[.!?])\s+", text):
        chunk = chunk.strip()
        if chunk:
            out.append(chunk[0].upper() + chunk[1:])
    return " ".join(out)


def clean(text: str, *, stats: CleanStats | None = None) -> str:
    """Приводит сырую расшифровку к аккуратному тексту, не меняя смысла."""
    st = stats if stats is not None else CleanStats()
    if not text or not text.strip():
        return ""

    out = _demoji_and_space(text)

    # 1. Самокоррекции — до филлеров, иначе «ну» разрывает шаблон.
    for pattern, fn, label in (
        (_CORR_NE_A, _fix_ne_a, "не X, а Y"),
        (_CORR_IMEYU, _fix_imeyu, "я имею в виду"),
        (_CORR_NET, _fix_net, "X, нет, Y"),
        (_CORR_TOCHNEE, _fix_tochnee, "X, точнее Y"),
    ):
        out, n = pattern.subn(fn, out)
        if n:
            st.removed_corrections += n
            st.notes.append(f"самокоррекция: {label} ×{n}")

    # 2. Повторы слов и фрагментов.
    out, n1 = _WORD_REPEAT.subn(r"\1", out)
    out, n2 = _PHRASE_REPEAT.subn(r"\1", out)
    if n1 + n2:
        st.removed_repeats += n1 + n2
        st.notes.append(f"повторы ×{n1 + n2}")

    # 3. Слова-паразиты.
    out, n = _ALWAYS_RE.subn("", out)
    if n:
        st.removed_fillers += n
        st.notes.append(f"филлеры ×{n}")
    out, n = _EDGE_START_RE.subn("", out)
    if n:
        st.removed_fillers += n
        st.notes.append(f"филлеры в начале ×{n}")
    out, n = _EDGE_MID_RE.subn(",", out)
    if n:
        st.removed_fillers += n
        st.notes.append(f"филлеры между запятыми ×{n}")
    out, n = _EDGE_AFTER_COMMA_RE.subn(", ", out)
    if n:
        st.removed_fillers += n
        st.notes.append(f"филлеры после запятой ×{n}")

    # 4. Пунктуация и регистр.
    out = _COMMA_BEFORE_POTOMU.sub(r", \1 ", out)
    out = _COMMA_BEFORE_CONJ.sub(r", \1 ", out)
    out, n = _ENUM_SPLIT.subn(r". \1", out)
    if n:
        st.notes.append(f"перечисление: разделено на предложения ×{n}")
    out, n = _ENUM_DASH.subn(r"\1\2 — ", out)
    if n:
        st.notes.append(f"перечисление: тире вместо запятой ×{n}")
    if len(_ENUM_AT_START.findall(out)) >= 2:
        out, n = _ENUM_DASH_PLAIN.subn(r"\1\2 — ", out)
        if n:
            st.notes.append(f"перечисление: тире после порядкового слова ×{n}")
    out = _tidy_punct(out)
    out = _capitalize_sentences(out)
    if out and not re.search(r"[.!?…]$", out) and _words(out) >= 2:
        out += "."
    return out
