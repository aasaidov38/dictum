"""Убирает из собранного пакета то, что нужно компоновщику, но не нужно при работе.

PyInstaller кладёт рядом с программой всё, на что ссылается анализ импортов:
заголовочные файлы torch, статические библиотеки `.lib`, утилиту protoc,
модули компиляции графов (`torch._dynamo`, `torch._inductor`), наборы
тестов, бэкенд докачки Hugging Face и onnxruntime, который нужен только
для VAD-фильтра. Во время диктовки ничего из этого не загружается, но
место занимает: в полной сборке это около 200 МБ.

Скрипт ничего не удаляет безвозвратно: по умолчанию файлы переносятся в
карантин, откуда их можно вернуть одной командой `--restore`. Так видно,
что именно убрано, и откат не требует пересборки.

    python packaging/prune.py --package dist/dictum
    python packaging/prune.py --package dist/dictum --dry-run
    python packaging/prune.py --package dist/dictum --restore .dev/prune-quarantine

Запускается из build.ps1 сразу после PyInstaller, до копирования моделей,
чтобы в zip не попадало лишнее.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

# Группы: имя -> шаблоны относительно каталога пакета.
# Шаблон — glob; каталоги переносятся целиком.
GROUPS: dict[str, list[str]] = {
    # Заголовки C++: нужны только тем, кто собирает расширения против torch.
    "torch-headers": ["_internal/torch/include"],
    # Статические библиотеки и символы отладки: в работе участвуют только DLL.
    "torch-link": [
        "_internal/torch/**/*.lib",
        "_internal/torch/**/*.pdb",
        "_internal/torch/**/*.exp",
    ],
    # protoc.exe — компилятор protobuf, torch тянет его как утилиту сборки.
    "torch-tools": ["_internal/torch/bin"],
    # protoc.exe — компилятор protobuf, torch тянет его как утилиту сборки.
    "torch-tools": ["_internal/torch/bin"],
    # onnxruntime нужен только VAD-фильтру faster-whisper (vad_filter=False)
    # и ONNX-пути gigaam, которым программа не пользуется.
    "onnxruntime": ["_internal/onnxruntime"],
    # Бэкенд Xet для скачивания моделей с Hugging Face; сборка работает офлайн.
    "hf-xet": ["_internal/hf_xet"],
}

# Что сюда НЕ входит и почему (проверено побайтово, по одной группе за прогон):
#   * torch/testing и torch/distributed — GigaAM падает с «could not get source code»;
#   * torch/_dynamo и torch/_inductor — модель пунктуации не загружается с той же
#     ошибкой: transformers читает исходники через inspect, а PyInstaller кладёт
#     .py рядом с байткодом (module_collection_mode='pyz+py') — убрать исходник
#     значит сломать импорт;
#   * transformers/models/* — transformers открывает __init__.py семейств с диска.
# Это 155 → 137 МБ разницы: остальные группы проверены `dictum.exe diagnose`
# и `packaging/smoke.py` и работают без них.
SIZE_GROUPS = ()


def _mb(path: Path) -> float:
    if path.is_file():
        return path.stat().st_size / (1024 * 1024)
    total = 0
    for p in path.rglob("*"):
        try:
            if p.is_file():
                total += p.stat().st_size
        except OSError:
            pass
    return total / (1024 * 1024)


def _unique(paths: list[Path]) -> list[Path]:
    """Убирает вложенные пути: перенос каталога уже уносит его содержимое."""
    ordered = sorted({p.resolve() for p in paths}, key=lambda p: len(str(p)))
    result: list[Path] = []
    for p in ordered:
        if any(p == r or r in p.parents for r in result):
            continue
        result.append(p)
    return result


def collect(package: Path, group: str) -> list[Path]:
    found: list[Path] = []
    for pattern in GROUPS[group]:
        found.extend(package.glob(pattern))
    return _unique(found)


def plan(package: Path) -> list[tuple[str, list[Path]]]:
    return [(name, collect(package, name)) for name in GROUPS]


def move_to_quarantine(package: Path, target: Path, quarantine: Path) -> None:
    rel = target.relative_to(package)
    dest = quarantine / "package" / rel
    # Остатки прошлого прогона: shutil.move в существующий каталог вкладывает
    # источник внутрь (onnxruntime/onnxruntime), и восстановление потом
    # разносит эту вложенность по пакету. Чистим цель заранее.
    if dest.exists():
        if dest.is_dir():
            shutil.rmtree(dest)
        else:
            dest.unlink()
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(target), str(dest))


def restore_all(package: Path, quarantine: Path) -> int:
    root = quarantine / "package"
    if not root.is_dir():
        print(f"Карантин пуст: {root}", file=sys.stderr)
        return 1
    restored = 0
    for src in sorted(root.rglob("*")):
        rel = src.relative_to(root)
        dest = package / rel
        if src.is_file():
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
            restored += 1
    # Манифест пересоздаём пустым: карантин разобран.
    for leftover in sorted(root.rglob("*"), reverse=True):
        if leftover.is_dir() and not any(leftover.iterdir()):
            leftover.rmdir()
    if root.is_dir():
        shutil.rmtree(root, ignore_errors=True)
    print(f"Возвращено объектов: {restored}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Убрать из пакета ненужное при работе")
    ap.add_argument("--package", required=True, type=Path, help="каталог пакета (dist/dictum)")
    ap.add_argument("--quarantine", type=Path, default=None,
                    help="куда складывать убранное (по умолчанию <package>/../prune-quarantine)")
    ap.add_argument("--dry-run", action="store_true", help="только показать, что будет убрано")
    ap.add_argument("--restore", type=Path, default=None, metavar="QUARANTINE",
                    help="вернуть всё убранное обратно в пакет")
    ap.add_argument("--drop-groups", default="", help="не трогать эти группы (через запятую)")
    args = ap.parse_args(argv)

    package = args.package.resolve()
    if not (package / "_internal").is_dir():
        print(f"Не похоже на пакет PyInstaller: {package}", file=sys.stderr)
        return 2
    if args.restore is not None:
        return restore_all(package, args.restore.resolve())

    quarantine = args.quarantine or (package.parent / "prune-quarantine")
    quarantine = quarantine.resolve()
    skip = {g.strip() for g in args.drop_groups.split(",") if g.strip()}

    report: list[dict] = []
    total_mb = 0.0
    total_files = 0
    for name, items in plan(package):
        if name in skip or not items:
            continue
        mb = sum(_mb(p) for p in items)
        files = sum(1 for p in items for _ in ([p] if p.is_file() else p.rglob("*") if p.is_dir() else []))
        report.append({"group": name, "items": len(items), "mb": round(mb, 1)})
        total_mb += mb
        total_files += files
        print(f"{name:<22} {len(items):>4} объектов  {mb:8.1f} МБ")
        if args.dry_run:
            for p in items[:3]:
                print(f"    - {p.relative_to(package)}")
            if len(items) > 3:
                print(f"    ... и ещё {len(items) - 3}")
            continue
        for p in items:
            move_to_quarantine(package, p, quarantine)

    print(f"— итого {total_files} файлов, {total_mb:.1f} МБ")
    if not args.dry_run:
        manifest = quarantine / "manifest.json"
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_text(
            json.dumps({"package": str(package), "groups": report}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"Убранное лежит в {quarantine}")
        print(f"Вернуть: python packaging/prune.py --package \"{package}\" --restore \"{quarantine}\"")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
