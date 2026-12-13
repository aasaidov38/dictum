"""История диктовок: текст, движок, длительность и запись для повтора.

Хранится рядом с настройками, в `data/history`: `index.jsonl` — по строке на
диктовку, `*.wav` — аудио для повтора другим движком. Формат JSONL выбран
специально: файл можно прочитать глазами, а запись не требует базы и работает
без блокировок между процессами.

Правила:
  * храним последние `keep` записей (по умолчанию 100), старое удаляем вместе
    с WAV;
  * текст обрезаем до 20 000 символов: диктовка длиннее — это уже не диктовка;
  * битую строку индекса пропускаем, а не роняем историю целиком.
"""
from __future__ import annotations

import json
import logging
import threading
import uuid
from datetime import datetime
from pathlib import Path

from . import audio

LOG = logging.getLogger("dictum.history")

MAX_TEXT = 20_000
# Сколько последних WAV имеет смысл держать. 10 секунд речи — около 320 КБ,
# сто записей — примерно 30 МБ; это приемлемо для повтора и разбора ошибок.
DEFAULT_KEEP = 100


class History:
    def __init__(self, root: str | Path, keep: int = DEFAULT_KEEP) -> None:
        self.root = Path(root)
        self.keep = max(1, int(keep))
        self.index = self.root / "index.jsonl"
        self._lock = threading.RLock()

    # --- чтение -----------------------------------------------------------

    def _read(self) -> list[dict]:
        if not self.index.exists():
            return []
        rows: list[dict] = []
        try:
            for line in self.index.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    LOG.debug("битая строка истории пропущена")
                    continue
                if isinstance(entry, dict) and entry.get("id"):
                    rows.append(entry)
        except OSError as e:  # noqa: BLE001
            LOG.warning("история не прочитана: %s", e)
        return rows

    def _write(self, rows: list[dict]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.index.with_suffix(".tmp")
        text = "\n".join(json.dumps(row, ensure_ascii=False) for row in rows)
        if text:
            text += "\n"
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(self.index)

    def entries(self, limit: int | None = None) -> list[dict]:
        """Записи, новые первыми."""
        with self._lock:
            rows = list(reversed(self._read()))
        return rows[:limit] if limit else rows

    def get(self, entry_id: str) -> dict | None:
        for row in self.entries():
            if row.get("id") == entry_id:
                return row
        return None

    def audio(self, entry_id: str) -> Path | None:
        entry = self.get(entry_id)
        if not entry or not entry.get("wav"):
            return None
        path = self.root / str(entry["wav"])
        return path if path.is_file() else None

    # --- запись -----------------------------------------------------------

    def add(
        self,
        *,
        raw: str,
        text: str,
        app: str = "",
        engine: str = "",
        audio_ms: int = 0,
        total_ms: float = 0.0,
        inserted: bool = True,
        samples=None,
        sample_rate: int = 16_000,
    ) -> dict:
        entry = {
            "id": datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6],
            "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
            "app": str(app or "")[:200],
            "engine": str(engine or "")[:80],
            "audio_ms": int(audio_ms or 0),
            "total_ms": round(float(total_ms or 0.0), 2),
            "inserted": bool(inserted),
            "raw": str(raw or "")[:MAX_TEXT],
            "text": str(text or "")[:MAX_TEXT],
        }
        if samples is not None and len(samples):
            try:
                name = f"{entry['id']}.wav"
                audio.save_wav(self.root / name, samples, sample_rate)
                entry["wav"] = name
            except Exception as e:  # noqa: BLE001 - без WAV история всё равно полезна
                LOG.warning("аудио истории не сохранено: %s", e)
        with self._lock:
            rows = self._read()
            rows.append(entry)
            self._trim(rows)
            self._write(rows)
        return entry

    def _trim(self, rows: list[dict]) -> None:
        """Оставляет последние `keep` записей и убирает WAV выброшенных."""
        if len(rows) <= self.keep:
            return
        dropped, rows[:] = rows[: len(rows) - self.keep], rows[len(rows) - self.keep:]
        for entry in dropped:
            self._remove_wav(entry)

    def _remove_wav(self, entry: dict) -> None:
        name = entry.get("wav")
        if not name:
            return
        try:
            (self.root / str(name)).unlink(missing_ok=True)
        except OSError as e:  # noqa: BLE001
            LOG.debug("WAV истории не удалён: %s", e)

    def delete(self, entry_id: str) -> bool:
        with self._lock:
            rows = self._read()
            kept = [row for row in rows if row.get("id") != entry_id]
            if len(kept) == len(rows):
                return False
            for row in rows:
                if row.get("id") == entry_id:
                    self._remove_wav(row)
            self._write(kept)
        return True

    def clear(self) -> int:
        with self._lock:
            rows = self._read()
            for row in rows:
                self._remove_wav(row)
            self._write([])
        return len(rows)

    def size_bytes(self) -> int:
        total = 0
        for path in self.root.glob("*"):
            try:
                if path.is_file():
                    total += path.stat().st_size
            except OSError:
                continue
        return total


def open_history(keep: int = DEFAULT_KEEP) -> History:
    """История в папке настроек: `data/history` рядом с конфигом."""
    from . import config as cfg_mod

    return History(cfg_mod.config_dir() / "history", keep=keep)
