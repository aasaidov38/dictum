"""Сниппеты: короткая фраза превращается в длинный текст.

Пользователь говорит «мой адрес», а вставляется полный адрес с подъездом и
квартирой. Работает детерминированно и офлайн, как и словарь.

Правила безопасности те же, что у словаря:
  * совпадение только по целым словам: «мой адрес» не срабатывает внутри
    «мой адресок»;
  * длинные триггеры проверяются раньше коротких: «адрес офиса» важнее
    «адрес»;
  * без сниппетов текста не касаемся.

Переменные в тексте замены: ``{{date}}``, ``{{date_iso}}``, ``{{date_long}}``,
``{{time}}``, ``{{datetime}}``, ``{{weekday}}``, ``{{clipboard}}``,
``{{name}}``, ``{{first_name}}``, ``{{locale}}``. Неизвестная переменная
остаётся как написана.
"""
from __future__ import annotations

import re
from datetime import datetime

# Триггер длиннее этого не принимаем: это уже диктовка, а не команда.
MAX_TRIGGER = 100
# Буфер обмена в сниппете больше этого не подставляем: вставка такого текста
# дороже, чем польза, и легко получить мегабайт мусора.
MAX_CLIPBOARD = 2000

_MONTHS = (
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
)
_WEEKDAYS = (
    "понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье",
)

_VAR_RE = re.compile(r"\{\{\s*([a-z_]+)\s*\}\}", re.IGNORECASE)


def normalize(raw: dict | None) -> dict[str, str]:
    """Чистит словарь сниппетов: пустые и слишком длинные триггеры отбрасывает."""
    out: dict[str, str] = {}
    for trigger, replacement in (raw or {}).items():
        key = str(trigger or "").strip()
        text = str(replacement or "")
        if not key or not text.strip():
            continue
        if len(key) > MAX_TRIGGER:
            continue
        out[key] = text
    return out


def build_variables(
    *,
    now: datetime | None = None,
    clipboard: str | None = None,
    name: str = "",
) -> dict[str, str]:
    """Значения переменных для одного срабатывания сниппета."""
    moment = now or datetime.now()
    day = f"{moment.day} {_MONTHS[moment.month - 1]} {moment.year}"
    variables = {
        "date": moment.strftime("%d.%m.%Y"),
        "date_iso": moment.strftime("%Y-%m-%d"),
        "date_long": day,
        "time": moment.strftime("%H:%M"),
        "datetime": moment.strftime("%d.%m.%Y %H:%M"),
        "weekday": _WEEKDAYS[moment.weekday()],
        "locale": "ru-RU",
        "name": name,
        "first_name": name.split()[0] if name.strip() else "",
        "clipboard": (clipboard or "")[:MAX_CLIPBOARD],
    }
    return variables


def _resolve(text: str, variables: dict[str, str]) -> str:
    def repl(match: re.Match[str]) -> str:
        key = match.group(1).lower()
        return variables.get(key, match.group(0))

    return _VAR_RE.sub(repl, text)


def expand(text: str, snippets: dict[str, str], variables: dict[str, str] | None = None) -> str:
    """Заменяет триггеры сниппетов на их текст. Без сниппетов текст не меняется."""
    items = normalize(snippets)
    if not text or not items:
        return text
    variables = variables or build_variables()
    keys = sorted(items, key=len, reverse=True)
    pattern = re.compile(
        r"(?<!\w)(?:" + "|".join(re.escape(k) for k in keys) + r")(?!\w)",
        re.IGNORECASE,
    )
    by_fold = {k.casefold(): v for k, v in items.items()}
    seen: set[str] = set()

    def repl(match: re.Match[str]) -> str:
        key = match.group(0).casefold()
        replacement = by_fold.get(key)
        if replacement is None:
            return match.group(0)
        seen.add(key)
        return _resolve(replacement, variables)

    return pattern.sub(repl, text)


def triggered(text: str, snippets: dict[str, str]) -> list[str]:
    """Какие триггеры сработали бы на этом тексте (для предпросмотра в настройках)."""
    items = normalize(snippets)
    if not text or not items:
        return []
    keys = sorted(items, key=len, reverse=True)
    pattern = re.compile(
        r"(?<!\w)(?:" + "|".join(re.escape(k) for k in keys) + r")(?!\w)",
        re.IGNORECASE,
    )
    found = {m.group(0).casefold() for m in pattern.finditer(text)}
    by_fold = {k.casefold(): k for k in items}
    return [by_fold[key] for key in sorted(found, key=len, reverse=True)]
