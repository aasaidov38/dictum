"""История диктовок: запись, обрезка, удаление и WAV для повтора."""
from __future__ import annotations

import json
from types import SimpleNamespace

import numpy as np

from dictum.history import History


def tone(ms: int = 300, sr: int = 16_000) -> np.ndarray:
    n = int(sr * ms / 1000)
    return (0.1 * np.sin(np.arange(n) * 2 * np.pi * 440 / sr)).astype(np.float32)


def test_add_and_read_newest_first(tmp_path):
    h = History(tmp_path, keep=10)
    first = h.add(raw="один", text="Один.", engine="gigaam", audio_ms=1000, total_ms=1.2)
    second = h.add(raw="два", text="Два.", engine="whisper", audio_ms=900, total_ms=1.1)
    rows = h.entries()
    assert [row["id"] for row in rows] == [second["id"], first["id"]]
    assert rows[0]["text"] == "Два."
    assert rows[0]["engine"] == "whisper"


def test_wav_is_saved_and_found(tmp_path):
    h = History(tmp_path, keep=10)
    entry = h.add(raw="x", text="X.", samples=tone(), sample_rate=16_000)
    path = h.audio(entry["id"])
    assert path is not None and path.is_file()
    assert path.suffix == ".wav"


def test_trim_keeps_last_and_removes_old_wav(tmp_path):
    h = History(tmp_path, keep=3)
    made = [h.add(raw=str(i), text=str(i), samples=tone(100)) for i in range(5)]
    rows = h.entries()
    assert len(rows) == 3
    assert [row["id"] for row in rows] == [made[-1]["id"], made[-2]["id"], made[-3]["id"]]
    # WAV двух старых записей удалены
    assert h.audio(made[0]["id"]) is None
    assert h.audio(made[1]["id"]) is None
    assert h.audio(made[2]["id"]) is not None


def test_delete_removes_entry_and_wav(tmp_path):
    h = History(tmp_path, keep=10)
    entry = h.add(raw="x", text="X.", samples=tone())
    assert h.delete(entry["id"]) is True
    assert h.entries() == []
    assert h.audio(entry["id"]) is None
    assert h.delete("нет-такого") is False


def test_clear_removes_everything(tmp_path):
    h = History(tmp_path, keep=10)
    h.add(raw="x", text="X.", samples=tone())
    h.add(raw="y", text="Y.")
    assert h.clear() == 2
    assert h.entries() == []


def test_broken_line_is_skipped(tmp_path):
    h = History(tmp_path, keep=10)
    h.add(raw="x", text="X.")
    with h.index.open("a", encoding="utf-8") as fh:
        fh.write("{это не json}\n")
    assert len(h.entries()) == 1


def test_text_is_capped(tmp_path):
    h = History(tmp_path, keep=10)
    entry = h.add(raw="я" * 50_000, text="т" * 50_000)
    assert len(entry["text"]) == 20_000
    assert len(entry["raw"]) == 20_000


def test_entries_limit(tmp_path):
    h = History(tmp_path, keep=10)
    for i in range(5):
        h.add(raw=str(i), text=str(i))
    assert len(h.entries(limit=2)) == 2


def test_empty_history(tmp_path):
    h = History(tmp_path, keep=10)
    assert h.entries() == []
    assert h.get("x") is None
    assert h.audio("x") is None


def test_index_is_jsonl(tmp_path):
    h = History(tmp_path, keep=10)
    h.add(raw="x", text="X.")
    lines = h.index.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["text"] == "X."


def test_daemon_remembers_without_engine(tmp_path):
    # Демон без конструктора: проверяем запись истории, не поднимая модель.
    from dictum import daemon as dm

    d = dm.DictationDaemon.__new__(dm.DictationDaemon)
    d.history = History(tmp_path, keep=10)
    tr = SimpleNamespace(text="привет мир", engine="gigaam")
    clip = SimpleNamespace(samples=tone(), sample_rate=16_000)
    d._remember(clip, tr, "Привет, мир.", inserted=True, audio_ms=1200,
                total=1.4, title="Блокнот")
    rows = d.history.entries()
    assert rows[0]["text"] == "Привет, мир."
    assert rows[0]["engine"] == "gigaam"
    assert rows[0]["app"] == "Блокнот"
    assert d.history.audio(rows[0]["id"]) is not None


def test_daemon_retry_reports_missing_entry(tmp_path):
    from dictum import daemon as dm

    d = dm.DictationDaemon.__new__(dm.DictationDaemon)
    d.history = History(tmp_path, keep=10)
    result = d.retry_history("нет-такой")
    assert "error" in result


def test_daemon_retry_without_history():
    from dictum import daemon as dm

    d = dm.DictationDaemon.__new__(dm.DictationDaemon)
    d.history = None
    assert d.retry_history("x") == {"error": "история выключена"}


def test_ui_modules_import():
    import dictum.ui.history  # noqa: F401
    import dictum.ui.words  # noqa: F401
