"""Мастер настройки провайдера: ключ вводится скрыто и сразу шифруется.

Запускается двойным щелчком по setup-key.bat или командой:
    python -m dictum.setup_wizard

Ключ не печатается на экран, не попадает в аргументы командной строки
(а значит и в историю PowerShell) и сохраняется только в зашифрованном виде.
"""
from __future__ import annotations

import getpass
import sys

from . import config as cfg_mod
from . import secure
from .providers import list_models


def _out(text: str = "") -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass
    print(text)


def _ask(prompt: str) -> str:
    try:
        return input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        return ""


def main() -> int:
    _out("=" * 62)
    _out("  Dictum — настройка доступа к модели чистки текста")
    _out("=" * 62)
    _out("Ключ вводится скрыто и шифруется под вашу учётную запись Windows.")
    _out("")

    presets = cfg_mod.PRESETS
    for i, p in enumerate(presets, 1):
        _out(f"  {i:>2}. {p['label']:<22} {p['base_url']}")
        if p.get("note"):
            _out(f"      {p['note']}")
    _out("")

    raw = _ask("Номер варианта (Enter — отмена): ")
    if not raw.isdigit() or not (1 <= int(raw) <= len(presets)):
        _out("Отменено.")
        return 0
    preset = presets[int(raw) - 1]

    try:
        key = getpass.getpass("API-ключ (ввод не отображается): ").strip()
    except (EOFError, KeyboardInterrupt):
        key = ""

    cfg = cfg_mod.load()
    cfg_mod.add_provider(cfg, preset["id"], key=key, model="")
    cfg_mod.save(cfg)

    if key:
        _out(f"Ключ сохранён в зашифрованном виде: {secure.mask(key)}")
    else:
        _out("Ключ не задан — профиль сохранён без ключа.")

    prof = cfg_mod.get_profile(cfg, preset["id"])
    _out("")
    _out("Запрашиваю список моделей у провайдера...")
    models = list_models(prof) if prof else []
    if not models:
        _out("Список не получен (нет ключа, нет сети или закрыт доступ).")
        _out("Модель можно указать позже командой:")
        _out(f"  python -m dictum.cli set {preset['id']} --model <название>")
        return 0

    _out(f"Доступно моделей: {len(models)}")
    for i, m in enumerate(models[:60], 1):
        _out(f"  {i:>3}. {m}")
    if len(models) > 60:
        _out(f"       ... ещё {len(models) - 60}")

    pick = _ask("\nНомер модели для чистки (Enter — выбрать позже): ")
    if pick.isdigit() and 1 <= int(pick) <= min(len(models), 60):
        chosen = models[int(pick) - 1]
        entry = next(p for p in cfg["providers"] if p["id"] == preset["id"])
        entry["model"] = chosen
        cfg["routing"]["cleanup"] = [preset["id"]]
        cfg_mod.save(cfg)
        _out(f"\nВыбрана модель: {chosen}")
        _out("Проверка: python -m dictum.cli test " + preset["id"])
    else:
        _out("\nМодель не выбрана. Указать позже: python -m dictum.cli set <id> --model <название>")

    _out("")
    _out("Настройки: " + str(cfg_mod.config_path()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
