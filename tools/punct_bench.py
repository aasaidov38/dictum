"""Стенд: что даёт локальная пунктуация поверх GigaAM. Воспроизводимые цифры.

Для каждой записи из samples/*.wav (эталон — одноимённый .txt):
  1. распознаём GigaAM -> «сырой» текст;
  2. A: правила (rules.clean) на сыром тексте — как было до изменений;
  3. B: пунктуация (punctuate.restore) + правила — как стало.
Считаем CER/WER по словам (регистр и знаки bench.normalize выбрасывает, поэтому
они меряют только слова: пунктуация их двигать не должна), отдельно — качество
самой разметки (запятые, концы предложений, заглавные) и то, позвал бы
маршрутизатор LLM на каждом пути. Время — по каждому шагу отдельно.

Запуск (из корня проекта, как в README):
    $env:DICTUM_HOME="$PWD\\.dev\\home"; $env:PYTHONPATH="$PWD"; $env:HF_HOME="$PWD\\.dev\\hf"
    .\\.venv\\Scripts\\python.exe tools\\punct_bench.py [--dir samples] [--repeat 5] [--json out.json]
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dictum import audio  # noqa: E402
from dictum import config as cfg_mod  # noqa: E402
from dictum.bench import cer, load_cases, normalize, wer  # noqa: E402
from dictum.cleanup import punctuate, router, rules  # noqa: E402
from dictum.stt import build as build_engine  # noqa: E402

TOKEN = re.compile(r"[\w-]+[.,!?…;:]*", re.UNICODE)


def tokens(text: str) -> list[tuple[str, str, bool]]:
    """(слово без регистра/ё, знак после слова, начинается ли с заглавной)."""
    out = []
    for t in TOKEN.findall(text):
        m = re.match(r"([\w-]+)([.,!?…;:]*)", t)
        word, mark = m.group(1), m.group(2)
        kind = "," if "," in mark or ";" in mark or ":" in mark else ("." if mark else "")
        out.append((word.lower().replace("ё", "е"), kind, word[:1].isupper()))
    return out


def markup_scores(ref: str, hyp: str) -> dict:
    """Сравнение разметки на словах, которые совпали у эталона и гипотезы."""
    r, h = tokens(ref), tokens(hyp)
    sm = difflib.SequenceMatcher(a=[x[0] for x in r], b=[x[0] for x in h], autojunk=False)
    c_tp = c_fp = c_fn = s_tp = s_fp = s_fn = cap_ok = cap_n = 0
    for a, b, size in sm.get_matching_blocks():
        for k in range(size):
            _, rm, rc = r[a + k]
            _, hm, hc = h[b + k]
            c_tp += rm == "," and hm == ","
            c_fp += rm != "," and hm == ","
            c_fn += rm == "," and hm != ","
            s_tp += rm == "." and hm == "."
            s_fp += rm != "." and hm == "."
            s_fn += rm == "." and hm != "."
            cap_ok += rc == hc
            cap_n += 1
    return {"c": (c_tp, c_fp, c_fn), "s": (s_tp, s_fp, s_fn), "cap": (cap_ok, cap_n)}


def prf(tp: int, fp: int, fn: int) -> tuple[float, float, float]:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    f = 2 * p * r / (p + r) if p + r else 0.0
    return p, r, f


def llm_needed(raw: str, work: str, rules_text: str, rules_cut: bool) -> tuple[bool, str]:
    """Повторяет решение pipeline._try_llm: звали бы LLM или нет (без сети и денег)."""
    d = router.decide(work, llm_available=True)
    if work != raw and rules_cut:
        orig = router.decide(raw, llm_available=True)
        if orig.corrections or orig.bare_correction:
            return True, "оговорка вырезана правилами после пунктуации"
    if d.level == "rules":
        return False, d.reason
    if d.level != "llm_full" and not router.needs_llm(work, rules_text):
        return False, "правила справились"
    return True, d.reason


def cut_corrections(text: str) -> bool:
    stats = rules.CleanStats()
    rules.clean(text, stats=stats)
    return stats.removed_corrections > 0


def timed(fn, repeat: int):
    """Результат и медиана времени в мс (первый прогон — прогрев — не считается, если repeat > 1)."""
    out = fn()
    times = []
    for _ in range(max(repeat, 1)):
        t0 = time.perf_counter()
        out = fn()
        times.append((time.perf_counter() - t0) * 1000)
    return out, statistics.median(times)


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass
    ap = argparse.ArgumentParser(description="Замеры пунктуации поверх GigaAM")
    ap.add_argument("--dir", default=str(ROOT / "samples"))
    ap.add_argument("--repeat", type=int, default=5, help="сколько раз повторять шаг для медианы времени")
    ap.add_argument("--json", default="")
    args = ap.parse_args()

    cases = [c for c in load_cases(Path(args.dir)) if c.ref]
    if not cases:
        print(f"В {args.dir} нет пар wav+txt")
        return 1

    cfg = cfg_mod.load()
    cfg["stt"]["engine"] = "gigaam"
    engine = build_engine(cfg)
    t0 = time.perf_counter()
    engine.warmup()
    print(f"GigaAM: {engine.describe()}, прогрев {time.perf_counter() - t0:.1f} с")
    t0 = time.perf_counter()
    if not punctuate.is_available():
        print("Модель пунктуации недоступна — замерять нечего. Причина в логе выше / "
              "python -m dictum.cleanup.punctuate --download")
        return 2
    print(f"Модель пунктуации {punctuate.MODEL_REPO}: загрузка {time.perf_counter() - t0:.1f} с (один раз)\n")

    rows = []
    agg = {k: {"cer": 0.0, "wer": 0.0, "c": [0, 0, 0], "s": [0, 0, 0], "cap": [0, 0]} for k in ("raw", "rules", "punct+rules")}
    for case in cases:
        samples, sr = audio.load_wav(case.path)
        prepared = audio.for_asr(audio.Clip(samples=samples, sample_rate=sr))
        tr = engine.transcribe(prepared, audio.TARGET_SR)
        raw = tr.text

        a_text, a_ms = timed(lambda: rules.clean(raw), args.repeat)
        punct_text, p_ms = timed(lambda: punctuate.restore(raw), args.repeat)
        b_text, b_ms = timed(lambda: rules.clean(punct_text), args.repeat)
        a_llm, a_why = llm_needed(raw, raw, a_text, cut_corrections(raw))
        b_llm, b_why = llm_needed(raw, punct_text, b_text, cut_corrections(punct_text))

        variants = {"raw": raw, "rules": a_text, "punct+rules": b_text}
        row = {"case": case.name, "asr_ms": round(tr.ms), "audio_ms": tr.audio_ms,
               "rules_ms": round(a_ms, 2), "punct_ms": round(p_ms), "rules_after_punct_ms": round(b_ms, 2),
               "llm_without": a_llm, "llm_with": b_llm, "why_without": a_why, "why_with": b_why,
               "ref": case.ref, "texts": variants}
        for name, text in variants.items():
            row[f"cer_{name}"], row[f"wer_{name}"] = cer(case.ref, text), wer(case.ref, text)
            ms = markup_scores(case.ref, text)
            for key in ("c", "s", "cap"):
                for i, v in enumerate(ms[key]):
                    agg[name][key][i] += v
            agg[name]["cer"] += row[f"cer_{name}"]
            agg[name]["wer"] += row[f"wer_{name}"]
        rows.append(row)

        print(f"== {case.name}  ({tr.audio_ms / 1000:.1f} с аудио)")
        print(f"   эталон:      {case.ref}")
        print(f"   GigaAM:      {raw}")
        print(f"   правила:     {a_text}")
        print(f"   пункт+прав.: {b_text}")
        print(f"   ASR {tr.ms:.0f} мс | пунктуация {p_ms:.0f} мс | правила {a_ms:.1f}/{b_ms:.1f} мс | "
              f"LLM без/с пунктуацией: {'да' if a_llm else 'нет'} / {'да' if b_llm else 'нет'}")
        print(f"   маршрут без: {a_why}; с: {b_why}\n")

    n = len(rows)
    print("=== итог по корпусу (%d записей), средние ===" % n)
    print(f"{'вариант':<14}{'CER':>7}{'WER':>7}{'запятые P/R/F1':>20}{'концы пред. P/R/F1':>22}{'заглавные':>11}")
    summary = {}
    for name, a in agg.items():
        cp, cr, cf = prf(*a["c"])
        sp, sr_, sf = prf(*a["s"])
        cap = a["cap"][0] / a["cap"][1] if a["cap"][1] else 0.0
        summary[name] = {"cer": round(a["cer"] / n, 3), "wer": round(a["wer"] / n, 3),
                         "comma": [round(cp, 2), round(cr, 2), round(cf, 2)],
                         "sent_end": [round(sp, 2), round(sr_, 2), round(sf, 2)], "capital": round(cap, 2)}
        print(f"{name:<14}{a['cer'] / n:>7.3f}{a['wer'] / n:>7.3f}"
              f"{cp:>8.2f}/{cr:.2f}/{cf:.2f}{sp:>10.2f}/{sr_:.2f}/{sf:.2f}{cap:>11.2f}")
    med = lambda k: statistics.median(r[k] for r in rows)  # noqa: E731
    print("\nВремя на фразу (медиана по корпусу, мс):")
    print(f"  распознавание GigaAM  {med('asr_ms'):>8.0f}")
    print(f"  пунктуация            {med('punct_ms'):>8.0f}")
    print(f"  правила (на сыром)    {med('rules_ms'):>8.2f}")
    print(f"  правила (после пункт.){med('rules_after_punct_ms'):>8.2f}")
    llm_a = sum(r["llm_without"] for r in rows)
    llm_b = sum(r["llm_with"] for r in rows)
    print(f"\nФраз, которые маршрутизатор отправил бы в LLM: без пунктуации {llm_a}/{n}, с пунктуацией {llm_b}/{n}")

    if args.json:
        Path(args.json).write_text(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=2),
                                   encoding="utf-8")
        print(f"сохранено: {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
