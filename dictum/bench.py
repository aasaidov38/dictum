"""Стенд сравнения распознавателей: одни и те же записи, честные цифры.

Что считаем:
  * CER — доля ошибок в символах (главная метрика для русского: окончания);
  * WER — доля ошибок в словах;
  * задержку и скорость относительно реального времени.

Запуск:
    python -m dictum.bench --dir samples
    python -m dictum.bench --dir samples --engines gigaam,whisper --model small
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import audio
from . import config as cfg_mod
from .stt import EngineError, build as build_engine


def normalize(text: str) -> str:
    """Приводит текст к виду, в котором различия — только настоящие ошибки."""
    import re

    text = (text or "").lower().replace("ё", "е")
    text = re.sub(r"[^\w\s]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def edit_distance(a: list[str], b: list[str]) -> int:
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def cer(ref: str, hyp: str) -> float:
    r, h = normalize(ref), normalize(hyp)
    if not r:
        return 0.0 if not h else 1.0
    return round(edit_distance(list(r), list(h)) / len(r), 3)


def wer(ref: str, hyp: str) -> float:
    r, h = normalize(ref).split(), normalize(hyp).split()
    if not r:
        return 0.0 if not h else 1.0
    return round(edit_distance(r, h) / len(r), 3)


@dataclass
class Case:
    name: str
    path: Path
    ref: str = ""

    @property
    def seconds(self) -> float:
        x, sr = audio.load_wav(self.path)
        return round(len(x) / sr, 2)


@dataclass
class Row:
    engine: str
    case: str
    seconds: float
    ms: float
    text: str
    cer: float = -1.0
    wer: float = -1.0

    def as_dict(self) -> dict:
        return {
            "engine": self.engine,
            "case": self.case,
            "seconds": self.seconds,
            "ms": round(self.ms, 1),
            "cer": self.cer,
            "wer": self.wer,
            "text": self.text,
        }


@dataclass
class Summary:
    engine: str
    cer: float = 0.0
    wer: float = 0.0
    ms: float = 0.0
    audio_s: float = 0.0
    cases: int = 0
    rows: list[Row] = field(default_factory=list)

    @property
    def speed(self) -> float:
        return round(self.audio_s / (self.ms / 1000), 1) if self.ms else 0.0


def load_cases(folder: Path) -> list[Case]:
    cases: list[Case] = []
    for wav in sorted(folder.glob("*.wav")):
        ref_file = wav.with_suffix(".txt")
        ref = ref_file.read_text(encoding="utf-8").strip() if ref_file.exists() else ""
        cases.append(Case(name=wav.stem, path=wav, ref=ref))
    return cases


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass
    ap = argparse.ArgumentParser(prog="dictum.bench", description="Сравнение движков распознавания")
    ap.add_argument("--dir", required=True, help="папка с WAV и (необязательно) одноимёнными *.txt")
    ap.add_argument("--engines", default="whisper,gigaam")
    ap.add_argument("--model", default=None, help="переопределить модель у всех движков")
    ap.add_argument("--json", default="", help="куда сохранить результаты")
    args = ap.parse_args(argv)

    folder = Path(args.dir)
    cases = load_cases(folder)
    if not cases:
        print(f"В {folder} нет WAV-файлов")
        return 1
    print(f"Записей: {len(cases)}, суммарно {sum(c.seconds for c in cases):.1f} с\n")

    cfg = cfg_mod.load()
    summaries: list[Summary] = []
    for engine_name in [e.strip() for e in args.engines.split(",") if e.strip()]:
        cfg["stt"]["engine"] = engine_name
        if args.model:
            cfg["stt"].setdefault(engine_name, {})["model"] = args.model
        try:
            engine = build_engine(cfg)
        except EngineError as e:
            print(f"{engine_name}: {e}")
            continue
        summary = Summary(engine=engine_name)
        print(f"--- {getattr(engine, 'describe', lambda: engine_name)()}")
        try:
            engine.warmup()
        except Exception as e:  # noqa: BLE001
            print(f"  прогрев не удался: {e}")
            continue
        for case in cases:
            samples, sr = audio.load_wav(case.path)
            prepared = audio._resample(samples, sr, audio.TARGET_SR)  # noqa: SLF001
            t0 = time.perf_counter()
            tr = engine.transcribe(prepared, audio.TARGET_SR)
            ms = (time.perf_counter() - t0) * 1000
            row = Row(engine=engine_name, case=case.name, seconds=case.seconds, ms=ms, text=tr.text)
            if case.ref:
                row.cer = cer(case.ref, tr.text)
                row.wer = wer(case.ref, tr.text)
                summary.cer += row.cer
                summary.wer += row.wer
                summary.cases += 1
            print(f"  {case.name:<14} {case.seconds:>5.1f} с -> {ms:>7.0f} мс"
                  + (f"  CER {row.cer:.3f}  WER {row.wer:.3f}" if case.ref else "")
                  + f"  | {tr.text[:70]}")
            summary.rows.append(row)
            summary.ms += ms
            summary.audio_s += case.seconds
        if summary.cases:
            summary.cer = round(summary.cer / summary.cases, 3)
            summary.wer = round(summary.wer / summary.cases, 3)
        summaries.append(summary)
        print()

    print("=== итог ===")
    print(f"{'движок':<10} {'CER':>6} {'WER':>6} {'скорость':>10} {'всего':>8}")
    for s in summaries:
        print(f"{s.engine:<10} {s.cer if s.cases else '—':>6} {s.wer if s.cases else '—':>6}"
              f" {('x' + str(s.speed)):>10} {s.ms / 1000:>7.1f}с")

    if args.json:
        Path(args.json).write_text(
            json.dumps([{"engine": s.engine, "cer": s.cer, "wer": s.wer, "speed": s.speed,
                         "rows": [r.as_dict() for r in s.rows]} for s in summaries],
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"\nсохранено: {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
