"""Дымовая проверка собранного пакета: расшифровки, сравнение с эталоном.

Запускает exe на всех файлах из `samples`, каждым движком по отдельности,
и сравнивает результат с эталонными расшифровками. Уборка пакета (уровень А)
не должна менять ни одного символа, квантование (уровень Б) — менять только
там, где так решил замер CER/WER, поэтому сравнение необязательное.

    python packaging/smoke.py --exe dist/dictum/dictum.exe --out .dev/smoke/new
    python packaging/smoke.py --exe ... --baseline .dev/level-a --compare

Эталон — каталог, где лежат `<имя>.baseline.txt` (движок по умолчанию).
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run_capture(exe: Path, args: list[str], timeout: int = 300) -> tuple[str, int, int]:
    t0 = time.perf_counter()
    proc = subprocess.run([str(exe), *args], cwd=str(ROOT), capture_output=True, timeout=timeout)
    ms = int((time.perf_counter() - t0) * 1000)
    out = proc.stdout.decode("utf-8", "replace")
    err = proc.stderr.decode("utf-8", "replace")
    text = (out + err).strip()
    return text, proc.returncode, ms


def norm(text: str) -> str:
    lines = [ln.rstrip() for ln in text.replace("\r\n", "\n").split("\n")]
    return "\n".join(ln for ln in lines if ln.strip()).strip()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Проверить собранный пакет на файлах из samples")
    ap.add_argument("--exe", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path, help="куда сложить расшифровки")
    ap.add_argument("--engines", default="auto", help="через запятую: auto,whisper,gigaam")
    ap.add_argument("--baseline", type=Path, default=None, help="каталог с эталоном *.baseline.txt")
    ap.add_argument("--compare", action="store_true", help="сравнить с эталоном и упасть при расхождении")
    args = ap.parse_args(argv)

    exe = args.exe if args.exe.is_absolute() else (ROOT / args.exe)
    if not exe.is_file():
        print(f"Нет exe: {exe}", file=sys.stderr)
        return 2
    outdir = args.out if args.out.is_absolute() else (ROOT / args.out)
    outdir.mkdir(parents=True, exist_ok=True)

    wavs = sorted((ROOT / "samples").glob("*.wav"))
    if not wavs:
        print("Нет файлов в samples", file=sys.stderr)
        return 2

    engines = [e.strip() for e in args.engines.split(",") if e.strip()]
    problems: list[str] = []
    rows: list[tuple[str, str, int, str]] = []

    for wav in wavs:
        for engine in engines:
            extra = [] if engine == "auto" else ["--engine", engine]
            text, code, ms = run_capture(exe, ["file", str(wav), *extra])
            suffix = "" if engine == "auto" else f".{engine}"
            (outdir / f"{wav.stem}{suffix}.txt").write_text(text, encoding="utf-8")
            ok = code == 0 and len(norm(text)) > 40
            rows.append((wav.name, engine, ms, "ok" if ok else f"СБОЙ (код {code})"))
            if not ok:
                problems.append(f"{wav.name} [{engine}]: код {code}, {len(norm(text))} символов")
                continue
            if args.compare and args.baseline is not None and engine == "auto":
                ref = args.baseline / f"{wav.stem}.baseline.txt"
                if ref.is_file():
                    if norm(text) != norm(ref.read_text(encoding="utf-8")):
                        problems.append(f"{wav.name}: расшифровка отличается от эталона")
                        rows[-1] = (wav.name, engine, ms, "ОТЛИЧИЕ")

    for name, engine, ms, status in rows:
        print(f"{name:<18} {engine:<8} {ms:>7} мс  {status}")
    if args.compare:
        if problems:
            print("\nПроблемы:", file=sys.stderr)
            for p in problems:
                print(f"  - {p}", file=sys.stderr)
            return 1
        print("\nВсе расшифровки совпадают с эталоном.")
    elif problems:
        print("\nПроблемы:", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
