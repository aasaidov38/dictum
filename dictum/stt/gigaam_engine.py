"""Локальное распознавание через GigaAM (Сбер, открытая модель).

Сильная сторона — русский язык: модель обучена на нём целиком, поэтому
имена, падежи и числа даются заметно лучше, чем многоязычным Whisper того
же размера. Пунктуацию не расставляет — её восстанавливает слой чистки.

Что выяснено на практике (gigaam 0.1.0, torch 2.15, Windows):
  * пакет качает веса с CDN Сбера (не с HuggingFace), файл v2_ctc ~444 МиБ;
  * зависимости omegaconf и hydra-core пакет не подтягивает сам — без них
    даже `import gigaam` падает;
  * чекпоинт хранит конфиг как DictConfig, а torch >= 2.6 грузит файлы с
    weights_only=True — нужные классы разрешаем точечно, без отключения защиты;
  * штатные `transcribe(path)` и `prepare_wav` зовут внешний ffmpeg, а
    `transcribe_longform` требует pyannote и HF_TOKEN. Поэтому в обход них:
    подаём в модель тензор напрямую, а длинное аудио режем по паузам сами.
"""
from __future__ import annotations

import gc
import threading
import time
from pathlib import Path

import numpy as np

from .. import config as cfg_mod
from . import EngineClosed, EngineError, Transcript

# Порядок предпочтений: сначала v2 (быстрее и точнее), потом v1.
MODEL_CANDIDATES = ("v2_ctc", "v2_rnnt", "v1_ctc", "v1_rnnt")

SAMPLE_RATE = 16000
# У пакета жёсткий предел 25 с на один проход; берём запас.
MAX_CHUNK_S = 22.0
# Резать стараемся в этом окне до предела: короткие куски хуже по качеству.
MIN_CHUNK_S = 12.0
# Слишком короткий кусок энкодер переваривает плохо — добиваем тишиной.
MIN_INPUT_S = 0.5

# Классы, которые лежат в чекпоинте внутри конфига (проверено подбором).
_SAFE_GLOBALS = (
    ("omegaconf.dictconfig", "DictConfig"),
    ("omegaconf.listconfig", "ListConfig"),
    ("omegaconf.base", "ContainerMetadata"),
    ("omegaconf.base", "Metadata"),
    ("omegaconf.nodes", "AnyNode"),
    ("omegaconf.nodes", "StringNode"),
    ("omegaconf.nodes", "IntegerNode"),
    ("omegaconf.nodes", "FloatNode"),
    ("omegaconf.nodes", "BooleanNode"),
    ("collections", "defaultdict"),
    ("typing", "Any"),
    ("builtins", "dict"),
    ("builtins", "list"),
    ("builtins", "int"),
)


def _allow_checkpoint_classes() -> None:
    """Разрешает torch.load распаковать конфиг omegaconf (weights_only=True)."""
    import importlib

    import torch

    add = getattr(torch.serialization, "add_safe_globals", None)
    if add is None:  # старый torch: проверка weights_only там не включена
        return
    objs = []
    for mod, name in _SAFE_GLOBALS:
        try:
            objs.append(getattr(importlib.import_module(mod), name))
        except (ImportError, AttributeError):
            continue
    add(objs)


class GigaAMEngine:
    name = "gigaam"

    def __init__(self, model: str = "v2_ctc", language: str = "ru", models_dir: str = "") -> None:
        self.model_name = model
        self.language = language
        self.models_dir = Path(models_dir) if models_dir else cfg_mod.config_dir() / "models" / "gigaam"
        self._model = None
        self._loaded_name = ""
        self._lock = threading.Lock()
        self._infer_lock = threading.Lock()
        self._retry_at = 0.0
        self._closed = False

    # --- загрузка ---------------------------------------------------------

    def unload(self) -> None:
        """Отпускает модель и закрывает движок: повторная загрузка невозможна.

        Идущую загрузку не ждём (она держит `_lock` минутами при скачивании):
        флаг увидит `_ensure` и выбросит поднятые веса сам.
        """
        self._closed = True
        if self._lock.acquire(blocking=False):
            try:
                self._model = None
            finally:
                self._lock.release()
        gc.collect()

    def _ensure(self) -> None:
        # Блокировка нужна по той же причине, что и у Whisper: прогрев идёт в
        # фоне, и первая диктовка не должна запускать вторую загрузку.
        with self._lock:
            if self._closed:
                raise EngineClosed("GigaAM выгружен")
            if self._model is not None:
                return
            if time.monotonic() < self._retry_at:
                raise EngineError("загрузка GigaAM ранее не удалась, повтор временно отложен")
            try:
                self._load()
            except EngineError:
                self._retry_at = time.monotonic() + 30.0
                raise
            except Exception as e:  # noqa: BLE001
                self._retry_at = time.monotonic() + 30.0
                raise EngineError(f"не удалось загрузить GigaAM ({self.model_name}): {e}") from e
            if self._closed:  # unload() пришёл во время загрузки: веса не оставляем
                self._model = None
                raise EngineClosed("GigaAM выгружен")

    def _load(self) -> None:
        try:
            import torch

            import gigaam
        except ModuleNotFoundError as e:  # pragma: no cover - зависит от установки
            miss = e.name or "?"
            if miss in ("omegaconf", "hydra"):
                raise EngineError(
                    f"для GigaAM не хватает пакета {miss}: pip install omegaconf hydra-core"
                ) from e
            raise EngineError(f"для GigaAM не хватает пакета {miss} (pip install gigaam torch)") from e
        except ImportError as e:  # pragma: no cover
            raise EngineError(f"gigaam не импортируется (несовместимые версии torch?): {e}") from e

        try:
            _allow_checkpoint_classes()
        except Exception:  # noqa: BLE001 - не критично: упадёт понятнее ниже
            pass

        self.models_dir.mkdir(parents=True, exist_ok=True)
        order = [self.model_name] + [m for m in MODEL_CANDIDATES if m != self.model_name]
        errors: list[str] = []
        for name in order:
            try:
                model = gigaam.load_model(
                    name,
                    fp16_encoder=False,  # на CPU fp16 не нужен
                    use_flash=False,
                    device="cpu",
                    download_root=str(self.models_dir),
                )
            except OSError as e:  # сеть, диск, битый файл
                errors.append(f"{name}: {e}")
                # Сеть недоступна — перебор имён бессмыслен, но локальные
                # файлы других моделей могли уже лежать на диске.
                continue
            except Exception as e:  # noqa: BLE001 - пробуем следующее имя
                errors.append(f"{name}: {type(e).__name__}: {e}")
                continue
            if not (hasattr(model, "decoding") and hasattr(model, "head")):
                errors.append(f"{name}: это не модель распознавания речи")
                continue
            torch.set_grad_enabled(False)
            self._model = model
            self._loaded_name = name
            return
        detail = "; ".join(e[:200] for e in errors[:3])
        raise EngineError(f"не удалось загрузить ни одну модель GigaAM ({detail})")

    def warmup(self) -> None:
        """Грузит веса (первый раз — скачивает) и прогоняет пустой кусок."""
        self._ensure()
        with self._infer_lock:
            self._decode_chunk(np.zeros(SAMPLE_RATE, dtype=np.float32))

    # --- распознавание ----------------------------------------------------

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> Transcript:
        with self._infer_lock:
            try:
                return self._transcribe(audio, sample_rate)
            except EngineError:
                raise
            except Exception as e:  # noqa: BLE001 - демон не должен падать
                raise EngineError(f"сбой распознавания GigaAM: {type(e).__name__}: {e}") from e

    def _transcribe(self, audio: np.ndarray, sample_rate: int) -> Transcript:
        if sample_rate != SAMPLE_RATE:
            raise EngineError(f"GigaAM ждёт 16 кГц, получено {sample_rate}")
        self._ensure()
        x = np.asarray(audio, dtype=np.float32).reshape(-1)
        if not np.isfinite(x).all():
            x = np.nan_to_num(x, nan=0.0, posinf=0.0, neginf=0.0)
        t0 = time.perf_counter()
        parts: list[str] = []
        for chunk in split_by_pauses(x, SAMPLE_RATE):
            text = self._decode_chunk(chunk)
            if text:
                parts.append(text)
        text = " ".join(parts)
        ms = (time.perf_counter() - t0) * 1000
        return Transcript(
            text=text,
            engine=self.name,
            language=self.language,
            ms=ms,
            audio_ms=round(len(x) / SAMPLE_RATE * 1000, 1),
            segments=parts,
        )

    def _decode_chunk(self, chunk: np.ndarray) -> str:
        """Один проход модели по куску до ~22 с. Вход — тензор, без ffmpeg."""
        import torch

        if len(chunk) == 0:
            return ""
        need = int(MIN_INPUT_S * SAMPLE_RATE)
        if len(chunk) < need:
            chunk = np.concatenate([chunk, np.zeros(need - len(chunk), dtype=np.float32)])
        model = self._model
        if model is None:  # выгрузили между _ensure и проходом
            raise EngineClosed("GigaAM выгружен")
        wav = torch.from_numpy(np.ascontiguousarray(chunk)).to(model._device).to(model._dtype).unsqueeze(0)  # noqa: SLF001
        length = torch.full([1], wav.shape[-1], device=wav.device)
        with torch.inference_mode():
            encoded, encoded_len = model.forward(wav, length)
            raw = model.decoding.decode(model.head, encoded, encoded_len)
        return _as_text(raw)

    def describe(self) -> str:
        return f"GigaAM {self._loaded_name or self.model_name} (cpu)"

    def model_path(self) -> Path:
        """Путь к файлу весов (для диагностики)."""
        return self.models_dir / f"{self._loaded_name or self.model_name}.ckpt"


def split_by_pauses(audio: np.ndarray, sr: int = SAMPLE_RATE,
                    max_s: float = MAX_CHUNK_S, min_s: float = MIN_CHUNK_S) -> list[np.ndarray]:
    """Режет длинную запись на куски не длиннее max_s по самым тихим местам.

    Короткая запись возвращается как есть. Для длинной ищем самый тихий
    30-мс кадр в окне [min_s, max_s] от начала текущего куска и режем там:
    так слово почти никогда не разрывается посередине.
    """
    n = len(audio)
    max_n, min_n = int(max_s * sr), int(min_s * sr)
    if n <= max_n:
        return [audio]
    frame = int(0.03 * sr)
    chunks: list[np.ndarray] = []
    start = 0
    while n - start > max_n:
        lo, hi = start + min_n, start + max_n
        seg = audio[lo:hi]
        frames = len(seg) // frame
        if frames > 0:
            e = np.sqrt(np.mean(seg[: frames * frame].reshape(frames, frame) ** 2, axis=1))
            cut = lo + int(np.argmin(e)) * frame + frame // 2
        else:
            cut = hi
        chunks.append(audio[start:cut])
        start = cut
    chunks.append(audio[start:])
    return chunks


def _as_text(raw) -> str:  # noqa: ANN001 - тип зависит от версии пакета
    """Разные версии gigaam возвращают строку, dict или список сегментов."""
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw.strip()
    if isinstance(raw, dict):
        for key in ("transcription", "text", "result"):
            if key in raw:
                return str(raw[key]).strip()
        return ""
    if isinstance(raw, (list, tuple)):
        return " ".join(t for t in (_as_text(x) for x in raw) if t).strip()
    return str(raw).strip()
