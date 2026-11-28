"""Распознавание через faster-whisper (CTranslate2, CPU, int8).

Модель маленькая по умолчанию: диктовка должна отвечать за секунды, а не
за минуты. Словарь терминов передаётся как initial_prompt — это заметно
поднимает точность на именах, аббревиатурах и названиях продуктов.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

import numpy as np

from .. import config as cfg_mod
from . import EngineError, Transcript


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
        self.terms = [t for t in (terms or []) if t][:40]
        self.beam_size = beam_size
        self.models_dir = Path(models_dir) if models_dir else cfg_mod.config_dir() / "models" / "whisper"
        self._model = None
        self._lock = threading.Lock()
        self._infer_lock = threading.Lock()
        self._retry_at = 0.0

    @property
    def initial_prompt(self) -> str | None:
        if not self.terms:
            return None
        return "Термины: " + ", ".join(self.terms) + "."

    def _ensure(self) -> None:
        # Блокировка обязательна: прогрев идёт в фоне, а первая диктовка может
        # прийти раньше. Без неё модель грузится дважды — это лишние секунды.
        with self._lock:
            if self._model is not None:
                return
            if time.monotonic() < self._retry_at:
                raise EngineError("загрузка Whisper ранее не удалась, повтор временно отложен")
            try:
                self._load()
            except Exception as e:
                self._retry_at = time.monotonic() + 30.0
                raise EngineError(f"не удалось загрузить Whisper ({self.model_name}): {e}") from e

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
        self._ensure()
        t0 = time.perf_counter()
        segments, info = self._model.transcribe(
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
