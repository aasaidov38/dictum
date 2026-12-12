"""Движки распознавания речи.

Общий контракт: на вход float32 моно 16 кГц, на выход — `Transcript`.
Распознавателю не нужно расставлять знаки: этим занимается слой чистки,
поэтому движки можно сравнивать по голому качеству слов.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from typing import Callable, Protocol, runtime_checkable

import numpy as np

LOG = logging.getLogger("dictum.stt")

# Порядок отката для engine = "auto": сначала точный GigaAM, потом
# неприхотливый Whisper. Явные "gigaam"/"whisper" цепочку не используют.
AUTO_CHAIN: tuple[str, ...] = ("gigaam", "whisper")
ENGINE_CHOICES: tuple[str, ...] = ("auto",) + AUTO_CHAIN


@dataclass
class Transcript:
    text: str
    engine: str
    language: str = "ru"
    ms: float = 0.0          # сколько заняло распознавание
    audio_ms: float = 0.0    # длительность записи
    segments: list[str] = field(default_factory=list)

    @property
    def speed(self) -> float:
        """Во сколько раз быстрее реального времени (больше — лучше)."""
        return round(self.audio_ms / self.ms, 1) if self.ms else 0.0

    def as_dict(self) -> dict:
        return {
            "text": self.text,
            "engine": self.engine,
            "language": self.language,
            "ms": round(self.ms, 1),
            "audio_ms": self.audio_ms,
            "speed": self.speed,
        }


@runtime_checkable
class Engine(Protocol):
    name: str

    def warmup(self) -> None: ...

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> Transcript: ...


class EngineError(RuntimeError):
    pass


def _terms_from_config(cfg: dict) -> list[str]:
    """Термины для распознавателя: свои из настроек плюс встроенный глоссарий.

    Whisper получает их как initial_prompt и заметно лучше пишет латиницу;
    GigaAM подсказку не принимает, для него работает слой glossary в пайплайне.
    """
    cleanup = cfg.get("cleanup", {})
    terms = [str(t) for t in (cleanup.get("terms") or []) if str(t).strip()]
    if cleanup.get("glossary", True):
        try:
            from ..cleanup import glossary

            terms.extend(glossary.known_terms())
        except Exception:  # noqa: BLE001 - без подсказки распознавание работает
            pass
    return terms


def _build_one(cfg: dict, name: str, terms: list[str] | None = None) -> Engine:
    """Создаёт конкретный движок (без «auto»)."""
    stt = cfg.get("stt", {})
    language = stt.get("language", "ru")
    terms = terms if terms is not None else _terms_from_config(cfg)

    if name == "gigaam":
        from .gigaam_engine import GigaAMEngine

        opts = stt.get("gigaam", {})
        return GigaAMEngine(
            model=opts.get("model", "v2_ctc"),
            language=language,
            models_dir=opts.get("models_dir", ""),
        )
    if name == "whisper":
        from .whisper_engine import WhisperEngine

        opts = stt.get("whisper", {})
        return WhisperEngine(
            model=opts.get("model", "small"),
            device=opts.get("device", "cpu"),
            compute_type=opts.get("compute_type", "int8"),
            language=language,
            terms=terms,
            beam_size=int(opts.get("beam_size", 1)),
            models_dir=opts.get("models_dir", ""),
        )
    raise EngineError(f"неизвестный движок распознавания: {name}")


class AutoEngine:
    """Движок «auto»: первый рабочий из цепочки, остальные — запасные.

    Попытка ленивая: движок создаётся и загружается при первом warmup или
    transcribe. Пока ни одно распознавание не удалось, любой EngineError
    (нет torch, битые веса, не скачались) переводит на следующий движок, а
    то же аудио распознаётся им сразу. Выбранный движок запоминается.
    После первого успеха ошибка уходит наверх: это уже поломка посреди
    работы, и решает её вызывающий через `recover()`.
    """

    name = "auto"

    def __init__(
        self,
        cfg: dict,
        *,
        terms: list[str] | None = None,
        chain: tuple[str, ...] = AUTO_CHAIN,
        factory: Callable[[str], Engine] | None = None,
    ) -> None:
        self._chain = tuple(chain)
        self._factory = factory or (lambda n: _build_one(cfg, n, terms))
        self._idx = 0
        self._engine: Engine | None = None
        self._confirmed = False
        self._lock = threading.RLock()

    # --- состояние --------------------------------------------------------

    @property
    def active_name(self) -> str:
        """Имя выбранного сейчас движка из цепочки."""
        with self._lock:
            return self._chain[self._idx]

    def describe(self) -> str:
        with self._lock:
            eng = self._engine
            name = self._chain[self._idx]
        inner = getattr(eng, "describe", lambda: name)() if eng is not None else name
        return f"auto -> {inner}"

    # --- внутреннее -------------------------------------------------------

    def _advance(self, why: object) -> None:
        """Переходит к следующему движку или сдаётся, если цепочка кончилась."""
        failed = self._chain[self._idx]
        self._engine = None
        self._confirmed = False
        if self._idx + 1 >= len(self._chain):
            # Индекс остаётся на последнем: состояние читаемо, а следующая
            # попытка (например, после освобождения памяти) создаст его заново.
            raise EngineError(f"ни один движок не заработал, последний ({failed}): {why}")
        self._idx += 1
        LOG.warning("движок %s недоступен (%s), откат на %s", failed, why, self._chain[self._idx])

    def _current(self) -> Engine:
        if self._engine is None:
            name = self._chain[self._idx]
            try:
                self._engine = self._factory(name)
            except EngineError:
                raise
            except Exception as e:  # noqa: BLE001 - сбой импорта тоже повод для отката
                raise EngineError(f"движок {name} не создался: {e}") from e
        return self._engine

    # --- контракт движка --------------------------------------------------

    def warmup(self) -> None:
        with self._lock:
            while True:
                try:
                    self._current().warmup()
                    return
                except EngineError as e:
                    if self._confirmed:
                        raise
                    self._advance(e)

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> Transcript:
        with self._lock:
            while True:
                try:
                    tr = self._current().transcribe(audio, sample_rate)
                except EngineError as e:
                    if self._confirmed:
                        raise
                    self._advance(e)
                    continue
                self._confirmed = True
                return tr

    def recover(self) -> None:
        """Реакция на поломку посреди работы: следующий движок цепочки.

        Если запасных не осталось, последний пересоздаётся с нуля (чистая
        модель, освобождённая память). Повторять распознавание вызывающий
        должен сам и не более одного раза.
        """
        with self._lock:
            failed = self._chain[self._idx]
            self._engine = None
            self._confirmed = False
            if self._idx + 1 < len(self._chain):
                self._idx += 1
                LOG.warning("движок %s сломался посреди работы, перехожу на %s",
                            failed, self._chain[self._idx])
            else:
                LOG.warning("движок %s сломался посреди работы, пересоздаю", failed)


def build(cfg: dict, *, terms: list[str] | None = None) -> Engine:
    """Создаёт движок по настройкам: stt.engine = auto | gigaam | whisper.

    "auto" возвращает `AutoEngine` с откатом GigaAM -> Whisper; явные
    значения дают сам движок без откатов.
    """
    name = (cfg.get("stt", {}).get("engine") or "auto").lower()
    if name == "auto":
        return AutoEngine(cfg, terms=terms)
    return _build_one(cfg, name, terms)
