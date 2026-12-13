"""Локальное восстановление пунктуации и регистра (sbert_punc_case_ru).

Зачем. GigaAM отдаёт голые слова в нижнем регистре, и маршрутизатор из-за
этого гонит почти каждую фразу в LLM (2–3 с и деньги). Модель Контур-ИИ
`kontur-ai/sbert_punc_case_ru` (BERT-large, ~850 МБ, CPU) ставит запятые,
точки, вопросительные знаки и заглавные за доли секунды.

Что выяснено на практике:
  * отдельного пакета на PyPI нет — это репозиторий на HuggingFace; нужен
    только `transformers` (torch в venv уже стоит);
  * репозиторий содержит свой python-код, но мы его НЕ запускаем
    (trust_remote_code не нужен): логика декодирования — десяток строк,
    она переписана здесь;
  * модель большая, поэтому во время диктовки веса никогда не качаются:
    только из локального кэша. Скачать заранее: `python -m dictum.cleanup.punctuate --download`.

Контракт: `restore(text)` не бросает исключений. Любой сбой (нет пакета, нет
весов, ошибка инференса, модель потеряла слова) — возвращается исходный
текст и пишется предупреждение: пунктуация не должна ломать диктовку.
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from dataclasses import dataclass

from ..stt import EngineError
from .router import looks_punctuated

# transformers 5.x умеет пропускать слои через пакет kernels, и в собранном
# приложении он падает: PyInstaller не кладёт данные этого пакета, а в
# упаковке 0.2.1 его не было вовсе — загрузка заканчивалась
# «Cannot load dependency data, is `kernels` correctly installed?».
# Обычный путь PyTorch для BERT работает всегда, поэтому просим его явно.
# Переменная должна стоять до импорта transformers — он читает её при старте.
os.environ.setdefault("USE_KERNELS", "0")

LOG = logging.getLogger("dictum.punctuate")

MODEL_REPO = "kontur-ai/sbert_punc_case_ru"
# Тексты короче не трогаем: правила сами ставят заглавную и точку,
# а запятых в двух словах не бывает.
MIN_WORDS = 3
# Модель видит максимум 512 токенов (~200 слов); режем с запасом.
CHUNK_WORDS = 100
MAX_TOKENS = 510
RETRY_AFTER_S = 30.0

_LABELS = ("LOWER_O", "LOWER_PERIOD", "LOWER_COMMA", "LOWER_QUESTION",
           "UPPER_O", "UPPER_PERIOD", "UPPER_COMMA", "UPPER_QUESTION",
           "UPPER_TOTAL_O", "UPPER_TOTAL_PERIOD", "UPPER_TOTAL_COMMA", "UPPER_TOTAL_QUESTION")
_PUNC = {"O": "", "PERIOD": ".", "COMMA": ",", "QUESTION": "?"}
# id классов в config.json модели идут с единицы: 1 = LOWER_O ... 12 = UPPER_TOTAL_QUESTION.
_ID2LABEL = {i + 1: lab for i, lab in enumerate(_LABELS)}

_END_MARK = re.compile(r"[.,;:!?…]$")
_WORD_CHARS = re.compile(r"[\w]+", re.UNICODE)


class PunctuateError(EngineError):
    """Модель пунктуации недоступна (нет пакета или весов)."""


@dataclass
class PunctResult:
    text: str
    applied: bool = False
    note: str = ""
    ms: float = 0.0


# --- модель ---------------------------------------------------------------

class _Sbert:
    """Обёртка над токенизатором и BertForTokenClassification."""

    def __init__(self, tokenizer, model, torch) -> None:  # noqa: ANN001
        self.tok = tokenizer
        self.model = model
        self.torch = torch

    def punctuate_words(self, words: list[str]) -> list[str]:
        """Слова (нижний регистр) -> слова со знаками и регистром."""
        if not words:
            return []
        enc = self.tok(words, is_split_into_words=True)
        if len(enc["input_ids"]) > MAX_TOKENS + 2:
            if len(words) == 1:  # одно «слово» длиннее окна — не трогаем
                return list(words)
            mid = len(words) // 2
            return self.punctuate_words(words[:mid]) + self.punctuate_words(words[mid:])
        torch = self.torch
        with torch.inference_mode():
            logits = self.model(
                input_ids=torch.tensor([enc["input_ids"]]),
                attention_mask=torch.tensor([enc["attention_mask"]]),
            ).logits
        pred = logits.argmax(-1)[0].tolist()
        word_ids = enc.word_ids()
        out: list[str] = []
        for i, w in enumerate(words):
            label = _ID2LABEL.get(pred[word_ids.index(i)] if i in word_ids else 0, "LOWER_O")
            out.append(_decorate(w, label))
        return out


def _decorate(word: str, label: str) -> str:
    case, _, punc = label.rpartition("_")
    if case == "UPPER_TOTAL":
        word = word.upper()
    elif case == "UPPER":
        word = word[:1].upper() + word[1:]
    return word + _PUNC.get(punc, "")


_lock = threading.Lock()        # загрузка
_infer_lock = threading.Lock()  # инференс: модель одна, диктовки идут по очереди
_model: _Sbert | None = None
_retry_at = 0.0
_last_error = ""
# «Выключена пользователем»: после unload() модель не грузится снова ни из
# is_available(), ни из прогрева, который уже был в полёте, — пока кто-то явно
# не вызовет enable(). Без флага любой запоздавший вызов _ensure() поднимал
# 850 МБ весов обратно сразу после выгрузки.
_disabled = False


def _load(*, local_only: bool = True) -> _Sbert:
    try:
        import torch
        from transformers import AutoModelForTokenClassification, AutoTokenizer
    except ImportError as e:
        # Текст исключения важен: «нет transformers» и «transformers есть, но
        # не грузится из-за внутренней зависимости» лечатся по-разному.
        raise PunctuateError(
            "для расстановки пунктуации нужен пакет transformers (pip install transformers); "
            f"причина: {type(e).__name__}: {e}. "
            "До установки пунктуацию расставляют правила и LLM"
        ) from e
    try:
        tok = AutoTokenizer.from_pretrained(MODEL_REPO, strip_accents=False, local_files_only=local_only)
        mdl = AutoModelForTokenClassification.from_pretrained(MODEL_REPO, local_files_only=local_only)
    except Exception as e:  # noqa: BLE001 - OSError, ValueError, сеть
        # Печатаем и текст исключения: «весов нет в кэше» и «веса есть, но не
        # читаются» — разные поломки, и лечатся они по-разному.
        raise PunctuateError(
            f"модель пунктуации {MODEL_REPO} не загрузилась ({type(e).__name__}: {e}); "
            "скачайте её один раз: python -m dictum.cleanup.punctuate --download"
        ) from e
    # Важно: модель опубликована в fp16 (так записано в config.json), и на CPU
    # fp16-умножения матриц эмулируются — одна фраза считается 0,8 с вместо
    # 0,35 с в float32. Приводить к float32 сознательно не стали: выигрыш
    # 0,47 с стоит 800 МБ постоянной памяти, а диктовка живёт в лотке весь день.
    # Замеры и другие варианты (int8: 0,16 с, но теряются запятые) — PACKAGING.md.
    mdl.eval()
    torch.set_grad_enabled(False)
    return _Sbert(tok, mdl, torch)


def _ensure() -> _Sbert:
    global _model, _retry_at, _last_error
    with _lock:
        if _disabled:
            raise PunctuateError("модель пунктуации выключена")
        if _model is not None:
            return _model
        if time.monotonic() < _retry_at:
            raise PunctuateError(_last_error or "загрузка модели пунктуации ранее не удалась")
        try:
            _model = _load()
        except PunctuateError as e:
            _retry_at, _last_error = time.monotonic() + RETRY_AFTER_S, str(e)
            raise
        except Exception as e:  # noqa: BLE001
            _retry_at = time.monotonic() + RETRY_AFTER_S
            _last_error = f"не удалось загрузить модель пунктуации: {type(e).__name__}: {e}"
            raise PunctuateError(_last_error) from e
        if _disabled:  # unload() пришёл во время загрузки: веса не оставляем
            _model = None
            raise PunctuateError("модель пунктуации выключена")
        return _model


def is_available() -> bool:
    """Модель можно загрузить (пакет и веса на месте). Грузит её, если ещё не загружена."""
    try:
        _ensure()
        return True
    except PunctuateError:
        return False


def warmup() -> None:
    """Грузит веса и прогоняет одну фразу (для фонового прогрева демона)."""
    model = _ensure()
    with _infer_lock:
        model.punctuate_words(["проверка", "связи"])


def prefetch() -> threading.Thread:
    """Грузит модель в фоне (для старта демона), чтобы первая диктовка не ждала загрузку."""
    def work() -> None:
        try:
            warmup()
        except Exception as e:  # noqa: BLE001
            LOG.warning("прогрев модели пунктуации не удался: %s", e)

    t = threading.Thread(target=work, name="punct-prefetch", daemon=True)
    t.start()
    return t


def reset() -> None:
    """Сбрасывает кэш модели, паузу после сбоя и флаг «выключена» (нужно тестам)."""
    global _model, _retry_at, _last_error, _disabled
    with _lock:
        _model, _retry_at, _last_error = None, 0.0, ""
        _disabled = False


def enable() -> None:
    """Снимает запрет, поставленный unload(): пунктуация снова может грузиться."""
    global _disabled
    _disabled = False


def unload() -> bool:
    """Выгружает модель из памяти. True — веса действительно были загружены.

    Пунктуация весит ~850 МБ, и держать её, когда пользователь её выключил,
    незачем: возвращаем память системе сразу, а не после следующего перезапуска.

    Заодно ставит флаг «выключена»: prefetch()/is_available()/apply() больше
    не грузят веса, пока не вызван enable(). Идущую загрузку не ждём
    (она держит `_lock` на всё время чтения весов): `_ensure` увидит флаг и
    сам выбросит результат; в этом случае возвращается False.
    """
    global _model, _retry_at, _last_error, _disabled
    _disabled = True
    had = False
    if _lock.acquire(blocking=False):
        try:
            had = _model is not None
            _model, _retry_at, _last_error = None, 0.0, ""
        finally:
            _lock.release()
    if had:
        import gc

        gc.collect()
    return had


# --- публичный API ----------------------------------------------------------

def _word_key(text: str) -> list[str]:
    """Слова без знаков и регистра — для проверки, что ничего не потеряно."""
    return [w.lower().replace("ё", "е") for w in _WORD_CHARS.findall(text)]


def _merge(original: list[str], predicted: list[str]) -> list[str]:
    """Накладывает ответ модели на исходные слова, не портя уже стоящую разметку."""
    out: list[str] = []
    for orig, pred in zip(original, predicted):
        mark = pred[-1] if pred and pred[-1] in ".,?" else ""
        body = pred[:-1] if mark else pred
        if _END_MARK.search(orig):  # знак у слова уже есть — второй не ставим
            mark = ""
        # Слова, где уже есть заглавные («GitHub», «API», «Дима»), оставляем как есть.
        word = orig if any(c.isupper() for c in orig) else body
        out.append(word + mark)
    return out


def _run(text: str) -> str:
    words = text.split()
    result: list[str] = []
    model = _ensure()
    with _infer_lock:
        for i in range(0, len(words), CHUNK_WORDS):
            chunk = words[i:i + CHUNK_WORDS]
            pred = model.punctuate_words([w.lower() for w in chunk])
            if len(pred) != len(chunk):
                raise PunctuateError("модель вернула другое число слов")
            result.extend(_merge(chunk, pred))
    return " ".join(result)


def apply(text: str, mode: str = "auto") -> PunctResult:
    """Расставляет знаки и заглавные с объяснением, что произошло. Не бросает исключений."""
    text = text if isinstance(text, str) else ""
    if (mode or "auto").lower() == "off":
        return PunctResult(text, note="пунктуация выключена (cleanup.punctuate = off)")
    if not text.strip():
        return PunctResult(text)
    if not _WORD_CHARS.search(text):
        return PunctResult(text, note="в тексте нет слов — пунктуация не нужна")
    if looks_punctuated(text):
        return PunctResult(text, note="текст уже размечен — пунктуация пропущена")
    if len(text.split()) < MIN_WORDS:
        return PunctResult(text, note=f"меньше {MIN_WORDS} слов — пунктуация пропущена")

    t0 = time.perf_counter()
    try:
        out = _run(text)
        if _word_key(out) != _word_key(text):
            raise PunctuateError("модель изменила набор слов")
    except Exception as e:  # noqa: BLE001 - диктовка важнее пунктуации
        msg = f"пунктуация не применена: {e}" if isinstance(e, PunctuateError) else \
            f"пунктуация не применена: сбой {type(e).__name__}: {e}"
        LOG.warning(msg)
        return PunctResult(text, note=msg, ms=(time.perf_counter() - t0) * 1000)
    ms = (time.perf_counter() - t0) * 1000
    return PunctResult(out, applied=True, note=f"пунктуация восстановлена моделью за {ms:.0f} мс", ms=ms)


def restore(text: str) -> str:
    """Текст без знаков и заглавных -> текст со знаками. При любом сбое — исходный."""
    return apply(text).text


def _main() -> int:
    import argparse
    import sys

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass
    ap = argparse.ArgumentParser(prog="dictum.cleanup.punctuate")
    ap.add_argument("--download", action="store_true", help="скачать веса модели (~850 МБ) в кэш HuggingFace")
    ap.add_argument("text", nargs="*", help="проверить на фразе")
    args = ap.parse_args()
    if args.download:
        from huggingface_hub import snapshot_download

        print(snapshot_download(MODEL_REPO))
    if args.text:
        print(restore(" ".join(args.text)))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
