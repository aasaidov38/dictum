"""Проверка микрофона: короткая запись, оценка уровня и вердикт.

Зачем отдельный модуль. Кнопка «Проверить микрофон» раньше только писала
уровень в журнал: пользователь нажимал её и не видел ничего. Здесь —
чистая логика без Tk и без звуковой карты: запись приходит снаружи, поэтому
модуль проверяется на синтетических массивах.

Пороги подобраны по опыту с обычной гарнитурой:
  * пик ниже -55 дБ — микрофон молчит или выбран не тот вход;
  * средний уровень ниже -45 дБ — речь слишком тихая, распознаватель
    проглотит окончания;
  * пик выше -1 дБ — перегрузка, звук «рвётся».
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable

import numpy as np

SILENT_PEAK_DB = -55.0
QUIET_RMS_DB = -45.0
LOUD_PEAK_DB = -1.0

# Длительность пробной записи: одна константа на демон и окно, чтобы надпись
# «запишу N секунды» не расходилась с тем, сколько на самом деле пишем.
MIC_TEST_SECONDS = 4.0


class _SavedDevice:
    """Маркер «взять микрофон из сохранённых настроек».

    Нужен отдельно от None: None — полноценный выбор «системный по умолчанию»,
    и пользователь, выбравший его в окне, не должен получить сохранённый.
    """

    def __repr__(self) -> str:  # pragma: no cover - только для отладки
        return "SAVED_DEVICE"


SAVED_DEVICE = _SavedDevice()

VERDICTS = {
    "ok": "Уровень в норме",
    "quiet": "Слишком тихо",
    "silent": "Микрофон молчит",
    "loud": "Перегрузка",
    "error": "Запись не удалась",
}


def _db(value: float) -> float:
    return round(20.0 * math.log10(max(float(value), 1e-9)), 1)


def rms_db(samples: np.ndarray) -> float:
    """Средний уровень в дБFS: -120 для тишины, 0 для полной шкалы."""
    if not len(samples):
        return -120.0
    mean = float(np.mean(np.square(samples, dtype=np.float64)))
    return _db(math.sqrt(max(mean, 1e-18)))


def peak_db(samples: np.ndarray) -> float:
    if not len(samples):
        return -120.0
    return _db(float(np.max(np.abs(samples))))


@dataclass
class MicReport:
    """Что показать пользователю после проверки."""

    seconds: float
    sample_rate: int
    level_db: float          # средний (RMS), дБFS
    peak_db: float           # пик, дБFS
    xruns: int = 0
    text: str = ""           # что услышал распознаватель (пусто — не звали)
    error: str = ""

    @property
    def verdict(self) -> str:
        if self.error:
            return "error"
        if self.peak_db <= SILENT_PEAK_DB:
            return "silent"
        if self.level_db <= QUIET_RMS_DB:
            return "quiet"
        if self.peak_db >= LOUD_PEAK_DB:
            return "loud"
        return "ok"

    @property
    def ok(self) -> bool:
        return self.verdict == "ok"

    def headline(self) -> str:
        """Одна строка для виджета и трея."""
        if self.error:
            return f"Запись не удалась: {self.error}"
        base = VERDICTS[self.verdict]
        if self.verdict == "silent":
            return f"{base}: выберите другой микрофон в настройках"
        if self.verdict == "quiet":
            return f"{base}: говорите ближе или поднимите усиление"
        return base

    def details(self) -> list[str]:
        """Строки для окна проверки: всё, по чему видно причину."""
        lines = [
            f"Запись {self.seconds:.1f} с, {self.sample_rate} Гц",
            f"Средний уровень {self.level_db:.1f} дБ, пик {self.peak_db:.1f} дБ",
        ]
        if self.xruns:
            lines.append(f"Пропуски звука: {self.xruns} — микрофон или система не успевает")
        if self.text:
            lines.append(f"Распознано: «{self.text}»")
        elif self.ok:
            lines.append("Распознавание не проверялось: в записи не было речи")
        return lines

    def as_dict(self) -> dict:
        return {
            "verdict": self.verdict,
            "ok": self.ok,
            "seconds": round(self.seconds, 2),
            "sample_rate": self.sample_rate,
            "level_db": self.level_db,
            "peak_db": self.peak_db,
            "xruns": self.xruns,
            "text": self.text,
            "error": self.error,
        }


def analyze(samples: np.ndarray, sample_rate: int, *, xruns: int = 0) -> MicReport:
    """Оценка записанного фрагмента без распознавания."""
    samples = np.asarray(samples, dtype=np.float32).reshape(-1)
    seconds = round(len(samples) / sample_rate, 3) if sample_rate else 0.0
    return MicReport(
        seconds=seconds,
        sample_rate=int(sample_rate or 0),
        level_db=rms_db(samples),
        peak_db=peak_db(samples),
        xruns=int(xruns),
    )


def run(
    record: Callable[[float, Callable[[float], None]], tuple[np.ndarray, int, int]],
    *,
    seconds: float = 4.0,
    on_level: Callable[[float], None] | None = None,
) -> MicReport:
    """Записывает фрагмент и возвращает отчёт.

    `record(seconds, on_level)` возвращает (samples, sample_rate, xruns):
    так модуль не знает про sounddevice, а тесты подставляют готовый массив.
    Исключение записи превращается в отчёт с error — кнопка не должна
    оставлять пользователя без ответа.
    """
    try:
        samples, sample_rate, xruns = record(float(seconds), on_level or (lambda _v: None))
    except Exception as e:  # noqa: BLE001 - причина важна пользователю, а не тип
        return MicReport(seconds=0.0, sample_rate=0, level_db=-120.0, peak_db=-120.0,
                         error=f"{type(e).__name__}: {e}")
    return analyze(samples, int(sample_rate or 0), xruns=int(xruns or 0))


def attach_text(report: MicReport, text: str) -> MicReport:
    """Дописывает результат распознавания (меняет копию, а не исходный отчёт)."""
    return MicReport(
        seconds=report.seconds,
        sample_rate=report.sample_rate,
        level_db=report.level_db,
        peak_db=report.peak_db,
        xruns=report.xruns,
        text=(text or "").strip(),
        error=report.error,
    )
