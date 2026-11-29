"""Готовит веса к сборке пакета: whisper, GigaAM и модель пунктуации.

Зачем отдельный шаг. build.ps1 ничего не скачивает: он копирует готовые веса из
%APPDATA%\\dictum\\models и из кэша Hugging Face. На чистой машине и в CI этих
файлов нет, и получить их надо в том же виде, в каком их ждёт приложение:
раскладка кэша должна совпадать, иначе первый запуск полезет в сеть за весами,
которых в пакете не окажется.

Поэтому скрипт не льёт файлы напрямую, а пользуется самими движками приложения:
GigaAMEngine и WhisperEngine кладут веса ровно туда и так, как потом читают.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

# Скрипт запускают по пути (packaging\fetch_models.py), и тогда в sys.path
# попадает packaging, а не корень проекта: без этого не импортируется dictum.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _mb(path: Path) -> int:
    total = sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
    return round(total / 1_048_576)


def _snapshot_ready(repo_dir: Path, required: tuple[str, ...]) -> bool:
    """Готова ли выгрузка Hugging Face.

    Каталог репозитория появляется до того, как файлы докачались, поэтому
    смотрим на сами файлы в snapshots: прерванная загрузка не должна выглядеть
    готовой, иначе build.ps1 положит в пакет обрезанные веса.
    """
    snaps = repo_dir / "snapshots" if repo_dir.exists() else None
    if not snaps or not snaps.exists():
        return False
    for snap in snaps.iterdir():
        if snap.is_dir() and all((snap / name).is_file() for name in required):
            return True
    return False


def fetch_whisper(models_dir: Path) -> None:
    target = models_dir / "whisper"
    if _snapshot_ready(target / "models--Systran--faster-whisper-small", ("model.bin", "config.json")):
        print(f"whisper: уже есть ({_mb(target)} МБ), пропускаю")
        return
    from dictum.stt.whisper_engine import WhisperEngine

    print("whisper: скачиваю faster-whisper-small (~460 МБ)...")
    started = time.perf_counter()
    engine = WhisperEngine(models_dir=str(target))
    engine.warmup()
    print(f"whisper: готово, {_mb(target)} МБ за {time.perf_counter() - started:.0f} с")


def fetch_gigaam(models_dir: Path) -> None:
    target = models_dir / "gigaam"
    # 444 МБ — готовый чекпоинт; меньше — значит файл недокачан.
    if any(p.stat().st_size > 300 * 1024 * 1024 for p in target.glob("*.ckpt")):
        print(f"gigaam: уже есть ({_mb(target)} МБ), пропускаю")
        return
    from dictum.stt.gigaam_engine import GigaAMEngine

    print("gigaam: скачиваю v2_ctc (~444 МБ)...")
    started = time.perf_counter()
    engine = GigaAMEngine(models_dir=str(target))
    engine.warmup()
    print(f"gigaam: готово, {_mb(target)} МБ за {time.perf_counter() - started:.0f} с")


def fetch_punctuation(hf_hub: Path) -> None:
    marker = hf_hub / "models--kontur-ai--sbert_punc_case_ru"
    if _snapshot_ready(marker, ("config.json", "model.safetensors")):
        print(f"пунктуация: уже есть ({_mb(marker)} МБ), пропускаю")
        return
    from huggingface_hub import snapshot_download

    from dictum.cleanup.punctuate import MODEL_REPO

    print(f"пунктуация: скачиваю {MODEL_REPO} (~820 МБ)...")
    started = time.perf_counter()
    # cache_dir, а не HF_HUB_CACHE: переменную читают при импорте huggingface_hub,
    # и к этому моменту он уже импортирован шагом whisper.
    path = snapshot_download(MODEL_REPO, cache_dir=str(hf_hub))
    print(f"пунктуация: готово, {path} за {time.perf_counter() - started:.0f} с")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Скачать веса, которые build.ps1 копирует в пакет.",
    )
    ap.add_argument(
        "--models-dir",
        default=os.path.join(os.environ.get("APPDATA", ""), "dictum", "models"),
        help="каталог весов STT (по умолчанию %%APPDATA%%\\dictum\\models)",
    )
    ap.add_argument(
        "--hf-hub",
        default=os.path.join(Path.home(), ".cache", "huggingface", "hub"),
        help="кэш Hugging Face для модели пунктуации",
    )
    ap.add_argument("--skip-whisper", action="store_true")
    ap.add_argument("--skip-gigaam", action="store_true")
    ap.add_argument("--skip-punctuation", action="store_true")
    args = ap.parse_args(argv)

    models_dir = Path(args.models_dir)
    models_dir.mkdir(parents=True, exist_ok=True)

    steps = []
    if not args.skip_whisper:
        steps.append(("whisper", lambda: fetch_whisper(models_dir)))
    if not args.skip_gigaam:
        steps.append(("gigaam", lambda: fetch_gigaam(models_dir)))
    if not args.skip_punctuation:
        steps.append(("пунктуация", lambda: fetch_punctuation(Path(args.hf_hub))))

    for name, step in steps:
        try:
            step()
        except Exception as e:  # noqa: BLE001 - печатаем причину и выходим
            print(f"ОШИБКА на шаге «{name}»: {type(e).__name__}: {e}", flush=True)
            return 1

    print("Все веса на месте:")
    print(f"  {models_dir / 'whisper'}: {_mb(models_dir / 'whisper')} МБ")
    print(f"  {models_dir / 'gigaam'}: {_mb(models_dir / 'gigaam')} МБ")
    punct = Path(args.hf_hub) / "models--kontur-ai--sbert_punc_case_ru"
    print(f"  {punct}: {_mb(punct) if punct.exists() else 0} МБ")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
