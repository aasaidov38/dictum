"""Готовит модели для сборки: конвертация и квантование весов.

Модели в пакете — самая тяжёлая часть, и именно их сжимают аккуратно: после
каждого шага расшифровки и разметка сравниваются с исходными (см.
packaging/smoke.py и dictum/bench.py). Скрипт ничего не подменяет в собранном
пакете — он готовит отдельный каталог, который потом передаётся сборке:

    .\\.venv\\Scripts\\python.exe packaging\\quantize.py whisper ^
        --src "%USERPROFILE%\\.cache\\huggingface\\hub\\models--openai--whisper-small\\snapshots\\<rev>" ^
        --dst ".dev\\models-b\\whisper"

    .\\build.ps1 -ModelsDir ".dev\\models-b" -HfHub "%USERPROFILE%\\.cache\\huggingface\\hub"

Почему int8 для whisper безопасен: приложение и так грузит модель с
compute_type=int8, то есть веса квантуются в памяти при каждом старте.
Предварительно сохранённый int8 убирает только повторное квантование и
уменьшает файл вдвое; результат распознавания сравнивается побайтово.
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

WHISPER_REPO = "models--Systran--faster-whisper-small"
WHISPER_COPY = ("tokenizer.json", "vocabulary.txt", "preprocessor_config.json",
                "generation_config.json", "config.json")


def _mb(path: Path) -> float:
    if path.is_file():
        return path.stat().st_size / 1024 / 1024
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file()) / 1024 / 1024


def convert_whisper(src: Path, dst: Path) -> int:
    from ctranslate2.converters import TransformersConverter

    if not (src / "config.json").is_file():
        print(f"Нет config.json в {src}", file=sys.stderr)
        return 2
    out = dst / "model"
    if out.exists():
        shutil.rmtree(out)
    print(f"Конвертирую {src.name} -> int8 ({dst})...")
    conv = TransformersConverter(str(src))
    conv.convert(str(out), quantization="int8", force=True)
    print(f"  model.bin: {_mb(out / 'model.bin'):.0f} МБ")

    # faster-whisper ждёт model.bin, config.json, tokenizer.json и словарь
    # (vocabulary.txt или vocabulary.json — годится любой). Чего не хватает —
    # докладываем из исходного репозитория.
    for name in WHISPER_COPY:
        candidate = out / name
        if candidate.is_file():
            continue
        origin = src / name
        if origin.is_file():
            shutil.copy2(origin, candidate)
            print(f"  скопирован {name}")
    has_vocab = (out / "vocabulary.json").is_file() or (out / "vocabulary.txt").is_file()
    missing = [n for n in ("model.bin", "config.json", "tokenizer.json") if not (out / n).is_file()]
    if not has_vocab:
        missing.append("vocabulary.json|vocabulary.txt")
    if missing:
        print(f"  ! в результате нет: {', '.join(missing)}", file=sys.stderr)
        return 1
    return 0


def install_whisper(src_model: Path) -> int:
    """Раскладывает готовую модель в кэш-структуру Hugging Face под models/whisper."""
    dst = src_model.parent / "whisper" / WHISPER_REPO
    snap = dst / "snapshots" / "536b0662742c02347bc0e980a01041f333bce120"
    if snap.exists():
        shutil.rmtree(snap)
    snap.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src_model, snap)
    (dst / "refs").mkdir(parents=True, exist_ok=True)
    (dst / "refs" / "main").write_text("536b0662742c02347bc0e980a01041f333bce120", encoding="utf-8")
    print(f"готово: {dst} ({_mb(dst):.0f} МБ)")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Подготовка квантованных моделей для сборки")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("whisper", help="конвертировать openai/whisper-small в int8 CTranslate2")
    p.add_argument("--src", required=True, type=Path, help="снимок HF-модели с весами openai/whisper-small")
    p.add_argument("--dst", required=True, type=Path, help="куда положить: каталог models-b/whisper")

    args = ap.parse_args(argv)
    if args.cmd == "whisper":
        dst = args.dst.resolve()
        dst.mkdir(parents=True, exist_ok=True)
        code = convert_whisper(args.src.resolve(), dst)
        if code:
            return code
        return install_whisper(dst / "model")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
