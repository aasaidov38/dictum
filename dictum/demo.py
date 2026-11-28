"""Проверка ядра чистки на реальных русских фразах.

Запуск: python -m dictum.demo
С сетью: python -m dictum.demo --llm   (использует профили из настроек)
"""
from __future__ import annotations

import argparse
import sys
import textwrap

from . import config as cfg_mod
from .pipeline import process

SAMPLES: list[tuple[str, str]] = [
    (
        "филлеры в начале и в середине",
        "ну вот короче я посмотрел смету и там э-э не хватает трёх позиций",
    ),
    (
        "самокоррекция «не X, а Y»",
        "встречу перенесли не на среду, а на четверг",
    ),
    (
        "самокоррекция «нет,»",
        "позвони Диме в среду, нет, в четверг",
    ),
    (
        "самокоррекция «точнее»",
        "созвон в десять, точнее в одиннадцать тридцать",
    ),
    (
        "«я имею в виду»",
        "я имею в виду не сегодня, а завтра после обеда",
    ),
    (
        "повторы слов",
        "я я хотел сказать что что задача уже закрыта",
    ),
    (
        "числа и латиница (проверка защиты)",
        "подними версию до 2.4.1 и перезапусти nginx",
    ),
    (
        "перечисление (маршрут в LLM)",
        "надо сделать три вещи первое проверить логи второе обновить конфиг и третье перезапустить сервис",
    ),
    (
        "длинная фраза с оговоркой",
        "слушай ну я тут подумал и решил что отчёт надо сдать не в пятницу как договаривались а в понедельник потому что в пятницу у нас встреча с заказчиком",
    ),
]


def main(argv: list[str] | None = None) -> int:
    # Консоль Windows по умолчанию cp1251 — принудительно UTF-8, иначе кириллица ломается.
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass

    parser = argparse.ArgumentParser(description="Dictum: демонстрация чистки текста")
    parser.add_argument("--llm", action="store_true", help="использовать настроенные провайдеры LLM")
    parser.add_argument("--text", default="", help="своя фраза вместо примеров")
    args = parser.parse_args(argv)

    cfg = cfg_mod.load()
    samples = [(("своя фраза"), args.text)] if args.text else SAMPLES

    width = 78
    for i, (title, raw) in enumerate(samples, 1):
        result = process(raw, cfg, use_llm=args.llm)
        print(f"\n{'─' * width}")
        print(f"{i}. {title}")
        print(f"{'─' * width}")
        print("ВХОД:  " + raw)
        for chunk in result.text.split("\n"):
            for line in textwrap.wrap(chunk, width - 8) or [""]:
                print("ВЫХОД: " + line)
        meta = f"маршрут={result.level}  {result.total_ms} мс"
        if result.provider_id:
            meta += f"  провайдер={result.provider_id}/{result.model}"
        if not result.guard_ok:
            meta += f"  ЗАЩИТА: {result.guard_reason}"
        print("       " + meta)

    print(f"\n{'─' * width}")
    print("Профили в настройках:", [p["id"] for p in cfg["providers"]] or "не заданы")
    if not args.llm:
        print("Режим без сети: работали только детерминированные правила.")
        print("Для проверки LLM: python -m dictum.demo --llm (нужен профиль с ключом).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
