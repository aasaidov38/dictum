"""Собирает архив весов и манифест к нему.

Веса лежат отдельно от установщика: архив собирается один раз на набор моделей
и раздаётся с нашего сервера (зеркало — GitHub Release). Установщик и
обновления приложения весов не касаются.

    .\\.venv\\Scripts\\python.exe packaging\\make_models.py --package dist\\dictum --version v1
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVER_BASE = "https://dictum.saidov.dev/models"
RELEASE_BASE = "https://github.com/aasaidov38/dictum/releases/download"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def model_dirs(package: Path) -> dict[str, Path]:
    data = package / "data"
    return {"models": data / "models", "hf": data / "hf"}


def collect(package: Path) -> list[tuple[Path, str]]:
    entries: list[tuple[Path, str]] = []
    for name, base in model_dirs(package).items():
        if not base.is_dir():
            raise SystemExit(f"нет папки весов: {base}")
        for path in sorted(base.rglob("*")):
            if path.is_file():
                entries.append((path, f"{name}/{path.relative_to(base).as_posix()}"))
    if not entries:
        raise SystemExit("папки весов пусты")
    return entries


def build(package: Path, version: str, out: Path) -> tuple[Path, Path]:
    entries = collect(package)
    out.mkdir(parents=True, exist_ok=True)
    archive = out / f"models-{version}.zip"
    if archive.exists():
        archive.unlink()
    # Без сжатия: ckpt, safetensors и model.bin уже плотные, а deflate на
    # двух гигабайтах только съедает время сборки.
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as zf:
        for source, arcname in entries:
            zf.write(source, arcname)
    size = archive.stat().st_size
    digest = sha256_file(archive)
    manifest = {
        "version": version,
        "bytes": size,
        "sha256": digest,
        "urls": [
            f"{SERVER_BASE}/{version}/models-{version}.zip",
            f"{RELEASE_BASE}/models-{version}/models-{version}.zip",
        ],
        # Список, а не количество: приложение разбирает его как список, и на
        # числе ломалось с TypeError («int object is not iterable»). Число
        # файлов клиент по-прежнему терпит, но писать его незачем.
        "files": [{"path": arcname, "bytes": source.stat().st_size}
                  for source, arcname in entries],
    }
    manifest_path = out / f"models-{version}.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return archive, manifest_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Собрать архив весов и манифест")
    parser.add_argument("--package", type=Path, default=ROOT / "dist" / "dictum")
    parser.add_argument("--version", default="v1")
    parser.add_argument("--out", type=Path, default=ROOT / "dist" / "models")
    args = parser.parse_args(argv)
    archive, manifest = build(args.package, args.version, args.out)
    data = json.loads(manifest.read_text(encoding="utf-8"))
    print(f"архив: {archive} ({data['bytes'] / 1024 ** 3:.2f} ГиБ)")
    print(f"sha256: {data['sha256']}")
    print(f"манифест: {manifest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
