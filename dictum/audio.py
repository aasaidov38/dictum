"""Захват звука: запись с микрофона, обрезка тишины, приведение к 16 кГц.

Идея простая: пока зажата клавиша — пишем, отпустили — отдаём клип.
Ничего не решаем по тишине в реальном времени: обрезаем уже после записи,
поэтому случайный хлопок не начинает и не обрывает диктовку.
"""
from __future__ import annotations

import threading
import time
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np

TARGET_SR = 16000  # столько ждёт любой ASR


@dataclass
class Clip:
    """Записанный фрагмент: моно float32 в диапазоне -1..1."""

    samples: np.ndarray
    sample_rate: int
    xruns: int = 0

    @property
    def duration_ms(self) -> float:
        return round(len(self.samples) / self.sample_rate * 1000, 1) if self.sample_rate else 0.0

    @property
    def peak(self) -> float:
        return float(np.max(np.abs(self.samples))) if len(self.samples) else 0.0

    def to_16k(self) -> np.ndarray:
        return _resample(self.samples, self.sample_rate, TARGET_SR)


def list_input_devices() -> list[dict]:
    """Список микрофонов: имя, индекс и родная частота."""
    import sounddevice as sd

    out: list[dict] = []
    for idx, dev in enumerate(sd.query_devices()):
        if dev.get("max_input_channels", 0) < 1:
            continue
        out.append(
            {
                "index": idx,
                "name": dev["name"],
                "channels": dev["max_input_channels"],
                "rate": int(dev["default_samplerate"]),
                "default": idx == sd.default.device[0],
            }
        )
    return out


class Recorder:
    """Потоковая запись в память. start()/stop() вызываются по горячей клавише."""

    def __init__(self, device: int | str | None = None, sample_rate: int | None = None, *,
                 stream_idle_s: float = 30.0) -> None:
        self.device = device
        self.sample_rate = sample_rate
        self._stream = None
        self._chunks: list[np.ndarray] = []
        self._sr = TARGET_SR
        self._xruns = 0
        self.stream_idle_s = stream_idle_s
        self._lock = threading.Lock()
        self._buffer_lock = threading.Lock()
        self._idle_timer: threading.Timer | None = None
        self._active = False
        self._level = 0.0
        # Пол и пик для нормировки уровня: тихие гарнитуры и USB-микрофоны
        # дают речь около -50 дБ, громкие — около -20. Без адаптации шкала
        # либо не шевелится, либо всегда упирается в максимум.
        self._floor_db = -70.0
        self._peak_db = -25.0
        self._level_primed = False

    @property
    def level(self) -> float:
        """Сглаженный уровень последнего блока 0..1; 0.0, когда не пишем."""
        return self._level if self._active else 0.0

    def start(self) -> None:
        import sounddevice as sd

        with self._lock:
            self._cancel_idle_timer()
            with self._buffer_lock:
                self._chunks = []
                self._xruns = 0
                self._level = 0.0
                self._active = True
            if self._stream is not None:
                return
            try:
                info = sd.query_devices(self.device, "input")
                self._sr = int(self.sample_rate or info["default_samplerate"])
                self._stream = sd.InputStream(
                    device=self.device,
                    samplerate=self._sr,
                    channels=1,
                    dtype="float32",
                    callback=self._callback,
                )
                self._stream.start()
            except BaseException:
                self._close()
                raise

    def _callback(self, indata, frames, time_info, status) -> None:  # noqa: ANN001
        with self._buffer_lock:
            if self._active:
                if status:
                    self._xruns += 1
                self._chunks.append(indata.copy().reshape(-1))
                rms = float(np.sqrt(np.mean(np.square(indata, dtype=np.float64)))) if len(indata) else 0.0
                # Уровень для индикатора, а не для распознавания: считаем
                # громкость в дБ и нормируем между шумовым полом и плавающим
                # пиком речи. Тогда тихий микрофон и громкий дают одинаково
                # выразительную полоску, а настоящая тишина остаётся нулём.
                db = 20.0 * float(np.log10(rms + 1e-9))
                if not self._level_primed:
                    # Первый блок — точка отсчёта: он же пол. Иначе при старте
                    # в тишине шкала несколько секунд «догоняет» пол и
                    # индикатор показывает сигнал там, где его нет.
                    self._floor_db = db
                    self._peak_db = db + 6.0
                    self._level_primed = True
                if db < self._floor_db:
                    self._floor_db += (db - self._floor_db) * 0.5     # вниз быстро
                elif db - self._floor_db < 8.0:
                    # Чуть выше пола — это фон, а не речь: пол подтягивается.
                    self._floor_db += (db - self._floor_db) * 0.05
                self._floor_db = min(-25.0, max(-95.0, self._floor_db))
                self._peak_db = max(db, self._peak_db - 0.35)          # пик затухает
                self._peak_db = min(-3.0, max(self._floor_db + 6.0, self._peak_db))
                span = max(12.0, self._peak_db - self._floor_db)
                raw = min(1.0, max(0.0, (db - self._floor_db) / span))
                prev = self._level
                # Атака быстрая, спад тоже заметный: иначе индикатор залипает
                # на максимуме между слогами и полоски выглядят ровной стеной.
                self._level = prev + (raw - prev) * (0.8 if raw > prev else 0.35)

    def stop(self, tail_ms: int = 150) -> Clip:
        with self._lock:
            if self._active and tail_ms > 0:
                time.sleep(tail_ms / 1000)
            with self._buffer_lock:
                self._active = False
                self._level = 0.0
                chunks, self._chunks = self._chunks, []
                sr, xruns = self._sr, self._xruns
                self._xruns = 0
            if self._stream is not None and self._idle_timer is None:
                timer = threading.Timer(self.stream_idle_s, self._close_idle)
                timer.daemon = True
                self._idle_timer = timer
                timer.start()
        samples = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)
        return Clip(samples=samples.astype(np.float32, copy=False), sample_rate=sr, xruns=xruns)

    def _cancel_idle_timer(self) -> None:
        if self._idle_timer is not None:
            self._idle_timer.cancel()
            self._idle_timer = None

    def _close_idle(self) -> None:
        with self._lock:
            if self._idle_timer is threading.current_thread():
                self._close()

    def _close(self) -> None:
        self._cancel_idle_timer()
        with self._buffer_lock:
            self._active = False
            self._chunks = []
            self._xruns = 0
        if self._stream is not None:
            self._stream.close()
            self._stream = None

    def close(self) -> None:
        with self._lock:
            self._close()

    @property
    def active(self) -> bool:
        with self._buffer_lock:
            return self._active


def prepare(clip: Clip, *, trim_db: float = -40.0, pad_ms: int = 120, normalize: bool = True) -> np.ndarray:
    """Убирает постоянный сдвиг, обрезает тишину по краям, выравнивает громкость."""
    x = clip.samples
    if x.size == 0:
        return x
    x = x - float(np.mean(x))
    peak = float(np.max(np.abs(x)))
    if peak == 0.0:
        return np.zeros(0, dtype=np.float32)
    peak_db = 20 * np.log10(peak)
    thr = max(trim_db, peak_db - 35)
    x = trim_silence(x, clip.sample_rate, trim_db=thr, pad_ms=pad_ms)
    if normalize and x.size:
        peak = float(np.max(np.abs(x)))
        if 0.0 < peak < 0.5:  # тихая запись — подтягиваем, чтобы ASR не глотал окончания
            x = x * min(10.0, 0.7 / peak)
    return np.clip(x, -1.0, 1.0).astype(np.float32)


def for_asr(clip: Clip) -> np.ndarray:
    return _resample(prepare(clip), clip.sample_rate, TARGET_SR)


def trim_silence(x: np.ndarray, sr: int, *, trim_db: float = -40.0, pad_ms: int = 120) -> np.ndarray:
    frame = max(1, int(sr * 0.02))
    n = x.size // frame
    if n < 2:
        return x
    rms = np.sqrt(np.mean(x[: n * frame].reshape(n, frame) ** 2, axis=1) + 1e-12)
    loud = np.where(20 * np.log10(rms + 1e-9) > trim_db)[0]
    if loud.size == 0:
        return np.zeros(0, dtype=np.float32)
    pad = max(1, int(sr * pad_ms / 1000 / frame))
    start = max(0, int(loud[0]) - pad) * frame
    end = min(n, int(loud[-1]) + 1 + pad) * frame
    return x[start:end]


def rms_db(x: np.ndarray) -> float:
    if not len(x):
        return -120.0
    return round(float(20 * np.log10(np.sqrt(np.mean(x.astype(np.float64) ** 2)) + 1e-9)), 1)


def describe_error(exc: BaseException) -> str:
    """Человеческое объяснение отказа микрофона вместо текста PortAudio.

    Пользователю важен следующий шаг: выключить другое приложение, разрешить
    доступ в Windows или выбрать другой вход. Текст ошибки библиотеки этого
    не говорит, поэтому раскладываем частые отказы на несколько фраз.
    """
    text = f"{type(exc).__name__}: {exc}".lower()
    if "invalid device" in text or "no default input" in text or "device not found" in text:
        return "Микрофон не найден — выберите другой вход в настройках"
    if "unavailable" in text or "busy" in text or "in use" in text or "occupied" in text:
        return "Микрофон занят другим приложением — закройте мессенджер или браузер с созвоном"
    if "permission" in text or "access" in text or "unanticipated host error" in text:
        return "Windows закрыл доступ к микрофону — Параметры → Конфиденциальность → Микрофон"
    if "sample rate" in text or "channels" in text or "invalid number" in text:
        return "Микрофон не поддерживает нужный формат записи — выберите другой вход"
    return "Не удалось открыть микрофон — проверьте, что он подключён"


def save_wav(path: str | Path, samples: np.ndarray, sr: int) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = np.clip(samples, -1.0, 1.0)
    pcm = (pcm * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(sr))
        w.writeframes(pcm.tobytes())
    return path


def load_wav(path: str | Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as w:
        sr = w.getframerate()
        channels = w.getnchannels()
        width = w.getsampwidth()
        data = w.readframes(w.getnframes())
    if width == 2:
        x = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
    elif width == 4:
        x = np.frombuffer(data, dtype=np.int32).astype(np.float32) / 2147483648.0
    elif width == 1:
        x = (np.frombuffer(data, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    else:
        raise ValueError(f"неизвестная разрядность WAV: {width * 8} бит")
    if channels > 1:
        x = x.reshape(-1, channels).mean(axis=1)
    return x.astype(np.float32), sr


def _resample(x: np.ndarray, src: int, dst: int) -> np.ndarray:
    """Приводит сигнал к нужной частоте с фильтрацией перед понижением."""
    if src == dst or not len(x):
        return x
    if src % dst == 0:
        factor = src // dst
        kernel = np.ones(factor, dtype=np.float32) / factor
        return np.convolve(x, kernel, mode="same")[::factor].astype(np.float32)
    n = int(round(len(x) * dst / src))
    if src > dst:
        cutoff = 0.45 * dst / src
        offsets = np.arange(-48, 49)
        kernel = 2 * cutoff * np.sinc(2 * cutoff * offsets) * np.hanning(offsets.size)
        kernel /= kernel.sum()
        padded = np.pad(x, (48, 48), mode="edge")
        x = np.convolve(padded, kernel, mode="valid")
    grid = np.arange(n) * (src / dst)
    return np.interp(grid, np.arange(len(x)), x).astype(np.float32)
