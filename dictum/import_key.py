"""Импорт ключа из уже настроенного хранилища (DeepSeek Harness или переменной среды).

Ключ читается программой, сразу шифруется через DPAPI и никогда не печатается:
на экран выводится только маска.

    python -m dictum.import_key --provider polza --from-dsh
    python -m dictum.import_key --provider groq --env GROQ_API_KEY
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

from . import config as cfg_mod
from . import secure


def _out(text: str = "") -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass
    print(text)


def read_dsh_credentials(name: str) -> str | None:
    """Достаёт плоский ключ вида `NAME: value` из .credentials.yaml Harness."""
    path = Path(os.environ.get("USERPROFILE", Path.home())) / ".dsh" / ".credentials.yaml"
    if not path.exists():
        return None
    pattern = re.compile(rf"^\s*{re.escape(name)}\s*:\s*(.+?)\s*$")
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = pattern.match(line)
        if m:
            value = m.group(1).strip().strip('"').strip("'")
            return value or None
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Импорт ключа в зашифрованное хранилище Dictum")
    parser.add_argument("--provider", required=True, help="id заготовки: polza, gptunnel, deepseek…")
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--from-dsh", action="store_true", help="взять из ~/.dsh/.credentials.yaml")
    src.add_argument("--env", metavar="NAME", help="взять из переменной среды")
    parser.add_argument("--model", default="", help="модель (можно выбрать позже)")
    args = parser.parse_args(argv)

    if args.from_dsh:
        env_name = args.provider.upper() + "_API_KEY"
        key = read_dsh_credentials(env_name)
        if not key:
            _out(f"В ~/.dsh/.credentials.yaml нет записи {env_name}.")
            return 1
        origin = f".credentials.yaml ({env_name})"
    else:
        key = (os.environ.get(args.env) or "").strip()
        if not key:
            _out(f"Переменная {args.env} пуста или не задана.")
            return 1
        origin = f"переменная {args.env}"

    cfg = cfg_mod.load()
    try:
        cfg_mod.add_provider(cfg, args.provider, key=key, model=args.model)
    except KeyError as e:
        _out(str(e))
        return 2
    cfg_mod.save(cfg)

    _out(f"Источник: {origin}")
    _out(f"Ключ сохранён в зашифрованном виде: {secure.mask(key)} (длина {len(key)})")
    _out(f"Настройки: {cfg_mod.config_path()}")
    _out(f"Дальше: python -m dictum.cli models {args.provider}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
