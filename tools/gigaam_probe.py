"""Быстрая проверка окружения GigaAM на одном файле.

Печатает версии библиотек, путь к модели, время загрузки и распознавания и
сам текст. Код возврата: 0 — всё работает, 1 — ошибка (с пояснением).

Запуск (из корня проекта):
    $env:DICTUM_HOME="$PWD\\.dev\\home"; $env:PYTHONPATH="$PWD"
    .\\.venv\\Scripts\\python.exe tools\\gigaam_probe.py samples\\01_tasks.wav
    .\\.venv\\Scripts\\python.exe tools\\gigaam_probe.py samples\\01_tasks.wav --model v2_rnnt
"""
from __future__ import annotations

import argparse
import sys
import time
from importlib import metadata
from pathlib import Path

# Скрипт лежит в tools/, пакет dictum — в корне проекта.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _version(pkg: str) -> str:
    try:
        return metadata.version(pkg)
    except metadata.PackageNotFoundError:
        return "не установлен"


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass
    ap = argparse.ArgumentParser(description="Проверка движка GigaAM на одном WAV")
    ap.add_argument("wav", help="путь к WAV-файлу")
    ap.add_argument("--model", default="v2_ctc", help="v2_ctc | v2_rnnt | v1_ctc | v1_rnnt")
    ap.add_argument("--models-dir", default="", help="куда класть веса (по умолчанию DICTUM_HOME/models/gigaam)")
    args = ap.parse_args(argv)

    wav = Path(args.wav)
    if not wav.is_file():
        print(f"Файл не найден: {wav}")
        return 1

    print("Версии:")
    for pkg in ("gigaam", "torch", "torchaudio", "omegaconf", "hydra-core", "sentencepiece", "numpy"):
        print(f"  {pkg:<14} {_version(pkg)}")

    from dictum import audio
    from dictum.stt import EngineError
    from dictum.stt.gigaam_engine import GigaAMEngine

    samples, sr = audio.load_wav(wav)
    prepared = audio._resample(samples, sr, audio.TARGET_SR)  # noqa: SLF001
    seconds = len(prepared) / audio.TARGET_SR
    print(f"\nФайл: {wav} ({seconds:.1f} с)")

    engine = GigaAMEngine(model=args.model, models_dir=args.models_dir)
    try:
        t0 = time.perf_counter()
        engine.warmup()
        load_s = time.perf_counter() - t0
        print(f"Модель:  {engine.describe()}")
        print(f"Веса:    {engine.model_path()}")
        print(f"Загрузка и прогрев: {load_s:.1f} с")

        t0 = time.perf_counter()
        tr = engine.transcribe(prepared, audio.TARGET_SR)
        dt = time.perf_counter() - t0
    except EngineError as e:
        print(f"\nОШИБКА: {e}")
        cause = e.__cause__
        if cause is not None:
            print(f"  причина: {type(cause).__name__}: {cause}")
        return 1
    except Exception as e:  # noqa: BLE001
        print(f"\nНЕОЖИДАННАЯ ОШИБКА: {type(e).__name__}: {e}")
        return 1

    speed = seconds / dt if dt else 0.0
    print(f"Распознавание: {dt * 1000:.0f} мс (x{speed:.1f} к реальному времени, кусков: {len(tr.segments)})")
    print(f"\nТекст: {tr.text}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
