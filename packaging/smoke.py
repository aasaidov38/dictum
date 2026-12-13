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
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _decode(raw: bytes) -> str:
    """Сборка пишет UTF-8, но старые сборки в перенаправленный вывод писали cp1251."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1251", "replace")


def run_capture(
    exe: Path, args: list[str], timeout: int = 300
) -> tuple[str, int, int, bool]:
    """Запускает exe с перенаправлением в файл, а не в трубу.

    Через трубу оконный exe не видит стандартный вывод и печатает только полосы
    загрузки весов. С файлом вывод доходит целиком — так же, как у пользователя
    в терминале.

    Возвращает вывод, код, время и признак таймаута. Таймаут — не падение:
    процесс мог просто подвиснуть (сеть, антивирус на свежей сборке), и тогда
    важно показать, на чём он остановился, а не только трейс subprocess.
    """
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".txt")
    tmp.close()
    timed_out = False
    code = -1
    try:
        t0 = time.perf_counter()
        # stdout — файл, а не труба: так exe видит дескриптор и печатает всё.
        with open(tmp.name, "wb") as fh:
            try:
                proc = subprocess.run(
                    [str(exe), *args],
                    cwd=str(ROOT),
                    stdout=fh,
                    stderr=subprocess.STDOUT,
                    timeout=timeout,
                )
                code = proc.returncode
            except subprocess.TimeoutExpired:
                timed_out = True
        ms = int((time.perf_counter() - t0) * 1000)
        text = _decode(Path(tmp.name).read_bytes()).strip()
        return text, code, ms, timed_out
    finally:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass


NOISE = ("Loading weights:", "it/s]", "s/it]")
# Строки, которые меняются от запуска к запуску: время, задержки, путь к модели.
VOLATILE = ("время:", "· ", "пунктуация восстановлена", "секунд")


def tail(text: str, limit: int = 6) -> list[str]:
    """Последние содержательные строки вывода.

    Нужны, когда запуск упал или не уложился в таймаут: по ним видно, на чём
    именно процесс встал (загрузка весов, распознавание, чистка).
    """
    lines = [ln.strip() for ln in text.replace("\r\n", "\n").split("\n")]
    return [ln for ln in lines if ln and not any(n in ln for n in NOISE)][-limit:]


def transcript(text: str) -> str:
    """Только расшифровка, без служебных строк.

    Служебных строк («движок:», «вход:») хватает, чтобы пройти порог по длине,
    даже когда распознавание вернуло пустоту. Поэтому проверяем строку «выход:».
    """
    for line in text.replace("\r\n", "\n").split("\n"):
        if line.strip().startswith("выход:"):
            return line.split(":", 1)[1].strip()
    return norm(text)



def norm(text: str) -> str:
    """Оставляет только смысловые строки: движок, вход, выход.

    Иначе сравнение ловит тайминги («время: распознавание 990 мс») и разницу
    в скорости загрузки моделей, которые к качеству текста отношения не имеют.
    """
    keep = []
    for line in text.replace("\r\n", "\n").split("\n"):
        if any(n in line for n in NOISE):
            continue
        stripped = line.strip()
        if stripped.startswith(("движок:", "вход:", "выход:")):
            keep.append(stripped)
    if keep:
        return "\n".join(keep)
    # Если формат не знаком (например, вывод упал) — вернуть всё, кроме мусора.
    lines = [ln.strip() for ln in text.replace("\r\n", "\n").split("\n")]
    return "\n".join(ln for ln in lines if ln and not any(n in ln for n in NOISE)).strip()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Проверить собранный пакет на файлах из samples")
    ap.add_argument("--exe", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path, help="куда сложить расшифровки")
    ap.add_argument("--engines", default="auto", help="через запятую: auto,whisper,gigaam")
    ap.add_argument("--timeout", type=int, default=300, help="сколько секунд ждать один запуск exe")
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
            text, code, ms, timed_out = run_capture(
                exe, ["file", str(wav), *extra], timeout=args.timeout
            )
            suffix = "" if engine == "auto" else f".{engine}"
            (outdir / f"{wav.stem}{suffix}.txt").write_text(text, encoding="utf-8")
            ok = not timed_out and code == 0 and len(transcript(text)) > 10
            rows.append((wav.name, engine, ms, "ok" if ok else f"СБОЙ (код {code}, {len(transcript(text))} символов)"))
            if not ok:
                reason = f"таймаут {args.timeout} с" if timed_out else f"код {code}"
                problems.append(
                    f"{wav.name} [{engine}]: {reason}, расшифровка «{transcript(text)[:80]}»"
                )
                for line in tail(text):
                    problems.append(f"    {line}")
                continue
            # GigaAM отдаёт текст без знаков, поэтому на нём пунктуация обязана
            # отработать. Молчаливый откат модели в 0.2.2 проходил проверку:
            # текст распознавался, а запятые терялись без единой ошибки.
            if engine == "gigaam" and "пунктуация не применена" in text:
                reason = next(
                    (ln.strip() for ln in text.splitlines() if "пунктуация не применена" in ln),
                    "причина не указана",
                )
                problems.append(f"{wav.name} [gigaam]: без модели пунктуации — {reason[:400]}")
                rows[-1] = (wav.name, engine, ms, "БЕЗ ПУНКТУАЦИИ")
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
