"""Распознавание через faster-whisper (CTranslate2, CPU, int8).

Модель маленькая по умолчанию: диктовка должна отвечать за секунды, а не
за минуты. Словарь терминов передаётся как initial_prompt — это заметно
поднимает точность на именах, аббревиатурах и названиях продуктов.
"""
from __future__ import annotations

import gc
import threading
import time
from pathlib import Path

import numpy as np

from .. import config as cfg_mod
from . import EngineClosed, EngineError, Transcript, merge_terms


class WhisperEngine:
    name = "whisper"

    def __init__(
        self,
        model: str = "small",
        device: str = "cpu",
        compute_type: str = "int8",
        language: str = "ru",
        terms: list[str] | None = None,
        beam_size: int = 1,
        models_dir: str = "",
    ) -> None:
        self.model_name = model
        self.device = device
        self.compute_type = compute_type
        self.language = language
        # Порядок и приоритет задаёт вызывающий (свои термины первыми);
        # здесь только дедупликация и общий лимит подсказки.
        self.terms = merge_terms(list(terms or []))
        self.beam_size = beam_size
        self.models_dir = Path(models_dir) if models_dir else cfg_mod.config_dir() / "models" / "whisper"
        self._model = None
        self._lock = threading.Lock()
        self._infer_lock = threading.Lock()
        self._retry_at = 0.0
        self._closed = False

    @property
    def initial_prompt(self) -> str | None:
        if not self.terms:
            return None
        return "Термины: " + ", ".join(self.terms) + "."

    def _ensure(self):  # noqa: ANN202
        """Возвращает загруженную модель (локальная ссылка переживёт unload)."""
        # Блокировка обязательна: прогрев идёт в фоне, а первая диктовка может
        # прийти раньше. Без неё модель грузится дважды — это лишние секунды.
        with self._lock:
            if self._closed:
                raise EngineClosed("Whisper выгружен")
            if self._model is not None:
                return self._model
            if time.monotonic() < self._retry_at:
                raise EngineError("загрузка Whisper ранее не удалась, повтор временно отложен")
            try:
                self._load()
            except Exception as e:
                self._retry_at = time.monotonic() + 30.0
                raise EngineError(f"не удалось загрузить Whisper ({self.model_name}): {e}") from e
            if self._closed:  # unload() пришёл во время загрузки: веса не оставляем
                self._model = None
                raise EngineClosed("Whisper выгружен")
            return self._model

    def unload(self) -> None:
        """Отпускает модель и закрывает движок: повторная загрузка невозможна.

        Не ждём окончания идущей загрузки: флаг увидит `_ensure` и выбросит
        поднятые веса сам. Диктовка, уже державшая локальную ссылку на модель,
        допишется, а память освободится после неё.
        """
        self._closed = True
        if self._lock.acquire(blocking=False):
            try:
                self._model = None
            finally:
                self._lock.release()
        gc.collect()

    def _load(self) -> None:
        try:
            from faster_whisper import WhisperModel
        except ImportError as e:  # pragma: no cover - зависит от установки
            raise EngineError("faster-whisper не установлен: pip install faster-whisper") from e
        self.models_dir.mkdir(parents=True, exist_ok=True)
        self._model = WhisperModel(
            self.model_name,
            device=self.device,
            compute_type=self.compute_type,
            download_root=str(self.models_dir),
        )

    def warmup(self) -> None:
        """Первый вызов качает модель и греет ядра — делаем это заранее."""
        self.transcribe(np.zeros(16000, dtype=np.float32))

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> Transcript:
        with self._infer_lock:
            return self._transcribe(audio, sample_rate)

    def _transcribe(self, audio: np.ndarray, sample_rate: int) -> Transcript:
        if sample_rate != 16000:
            raise EngineError(f"whisper ждёт 16 кГц, получено {sample_rate}")
        model = self._ensure()
        t0 = time.perf_counter()
        segments, info = model.transcribe(
            audio,
            language=self.language or None,
            beam_size=self.beam_size,
            vad_filter=False,  # тишину уже обрезали сами
            condition_on_previous_text=False,
            initial_prompt=self.initial_prompt,
            word_timestamps=False,
        )
        parts = []
        for segment in segments:
            if segment.no_speech_prob > 0.6 and segment.avg_logprob < -1.0:
                continue
            text = (segment.text or "").strip()
            if text:
                parts.append(text)
        text = " ".join(parts)
        if text.casefold().startswith("термины:"):
            text = ""
            parts.clear()
        ms = (time.perf_counter() - t0) * 1000
        return Transcript(
            text=text,
            engine=self.name,
            language=getattr(info, "language", self.language) or self.language,
            ms=ms,
            audio_ms=round(len(audio) / sample_rate * 1000, 1),
            segments=parts,
        )

    def describe(self) -> str:
        return f"faster-whisper {self.model_name} ({self.device}, {self.compute_type})"
