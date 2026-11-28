"""Тесты вставки (без реальной клавиатуры и буфера), guard и маршрутизации."""
from __future__ import annotations

import pytest

from dictum import insert
from dictum.cleanup import guard, router


# --- подмена WinAPI -------------------------------------------------------

class FakeClipboard:
    """Буфер обмена в памяти: содержимое, статус чтения и номер последовательности."""

    def __init__(self, text: str | None = None, status: str | None = None):
        self.text = text
        self.status = status or ("empty" if text is None else "ok")
        self.seq = 1

    def read(self):
        return self.status, self.text

    def write(self, text: str, private: bool) -> bool:
        self.text, self.status = text, "ok"
        self.seq += 1
        return True

    def clear(self) -> bool:
        self.text, self.status = None, "empty"
        self.seq += 1
        return True

    def user_copies(self, text: str) -> None:
        self.text, self.status = text, "ok"
        self.seq += 1


@pytest.fixture(autouse=True)
def _reset_insert_state(monkeypatch):
    """Хвост флага «идёт вставка» и цепочка буфера не должны переходить между тестами."""
    monkeypatch.setattr(insert, "_insert_until", 0.0)
    monkeypatch.setattr(insert, "_insert_depth", 0)
    monkeypatch.setattr(insert, "_chain", None)


@pytest.fixture
def clip(monkeypatch):
    fake = FakeClipboard("оригинал")
    monkeypatch.setattr(insert, "_read_clipboard", fake.read)
    monkeypatch.setattr(insert, "_write_clipboard", fake.write)
    monkeypatch.setattr(insert, "_clear_clipboard", fake.clear)
    monkeypatch.setattr(insert, "_clipboard_seq", lambda: fake.seq)
    monkeypatch.setattr(insert, "RESTORE_DELAY_S", 0)
    monkeypatch.setattr(insert, "_chain", None)
    monkeypatch.setattr(insert.time, "sleep", lambda s: None)
    monkeypatch.setattr(insert, "_wait_modifiers_released", lambda *a, **k: True)
    scheduled: list[int] = []
    monkeypatch.setattr(insert, "_schedule_restore", lambda: scheduled.append(insert._chain.gen) if insert._chain else None)
    fake.scheduled = scheduled
    return fake


# --- п.1: результат SendInput --------------------------------------------

def test_paste_fails_when_sendinput_blocked(clip, monkeypatch):
    monkeypatch.setattr(insert, "_send", lambda *inputs: 0)  # UIPI: события отброшены
    assert insert._paste("текст", 0, True) == insert._FAIL
    assert clip.text == "текст"          # диктовка осталась в буфере
    assert clip.scheduled == []          # и восстановление не запланировано


def test_insert_paste_mode_returns_false_and_keeps_text(clip, monkeypatch):
    monkeypatch.setattr(insert, "_send", lambda *inputs: 0)
    assert insert.insert_text("текст", mode="paste") is False
    assert clip.text == "текст"
    assert insert._chain is None         # восстановление отменено: буфер затирать нельзя


def test_auto_falls_back_to_typing_when_paste_blocked(clip, monkeypatch):
    calls = {"paste": 0, "type": 0}
    monkeypatch.setattr(insert, "_paste", lambda *a: calls.__setitem__("paste", calls["paste"] + 1) or insert._FAIL)
    monkeypatch.setattr(insert, "_type", lambda t: calls.__setitem__("type", calls["type"] + 1) or True)
    assert insert.insert_text("текст", mode="auto") is True
    assert calls == {"paste": 1, "type": 1}


def test_auto_reports_false_when_everything_blocked(clip, monkeypatch):
    monkeypatch.setattr(insert, "_send", lambda *inputs: 0)
    assert insert.insert_text("текст", mode="auto") is False


def test_type_stops_on_send_failure(monkeypatch):
    monkeypatch.setattr(insert.time, "sleep", lambda s: None)
    monkeypatch.setattr(insert, "_wait_modifiers_released", lambda *a, **k: True)
    sent: list[int] = []
    monkeypatch.setattr(insert, "_send", lambda *inputs: sent.append(len(inputs)) or len(inputs))
    assert insert._type("ab") is True
    monkeypatch.setattr(insert, "_send", lambda *inputs: 0)
    assert insert._type("ab") is False


def test_ctrl_released_when_v_fails(monkeypatch):
    monkeypatch.setattr(insert.time, "sleep", lambda s: None)
    log: list[tuple[int, bool]] = []

    def fake_send(*inputs):
        for item in inputs:
            log.append((item.union.ki.wVk, bool(item.union.ki.dwFlags & insert.KEYEVENTF_KEYUP)))
        # Ctrl проходит, а клавиша V — нет
        return 0 if inputs[0].union.ki.wVk == insert.VK_V else len(inputs)

    monkeypatch.setattr(insert, "_send", fake_send)
    assert insert._press_ctrl_v() is False
    assert log[-1] == (insert.VK_CONTROL, True)  # Ctrl обязан быть отпущен


# --- п.2, 3: цепочка восстановления буфера -------------------------------

def test_restore_returns_original(clip):
    assert insert._prepare_clipboard("диктовка", True) == insert._OK
    gen = insert._chain.gen
    insert._restore_worker(gen)
    assert clip.text == "оригинал"
    assert insert._chain is None


def test_second_dictation_chains_from_first_original(clip):
    insert._prepare_clipboard("первая", True)
    gen1 = insert._chain.gen
    insert._prepare_clipboard("вторая", True)   # буфер ещё содержит «первую»
    assert insert._chain.original == "оригинал"
    insert._restore_worker(gen1)                # устаревший таймер ничего не делает
    assert clip.text == "вторая"
    insert._restore_worker(insert._chain.gen)
    assert clip.text == "оригинал"


def test_restore_skipped_if_user_copied_something(clip):
    insert._prepare_clipboard("диктовка", True)
    clip.user_copies("новое от пользователя")
    insert._restore_worker(insert._chain.gen)
    assert clip.text == "новое от пользователя"


def test_chain_restarts_after_user_copy(clip):
    insert._prepare_clipboard("первая", True)
    clip.user_copies("своё")
    insert._prepare_clipboard("вторая", True)
    assert insert._chain.original == "своё"


def test_empty_clipboard_is_cleared_after_restore(clip):
    clip.clear()
    insert._prepare_clipboard("диктовка", True)
    insert._restore_worker(insert._chain.gen)
    assert clip.text is None


@pytest.mark.parametrize("status", ["nontext", "rich", "busy"])
def test_foreign_clipboard_is_not_touched(clip, monkeypatch, status):
    clip.text, clip.status = None, status
    seq = clip.seq
    assert insert._prepare_clipboard("диктовка", True) == insert._SKIP
    assert clip.seq == seq and insert._chain is None
    # режим auto при этом печатает посимвольно и не трогает буфер
    typed: list[str] = []
    monkeypatch.setattr(insert, "_type", lambda t: typed.append(t) or True)
    assert insert.insert_text("диктовка", mode="auto") is True
    assert typed == ["диктовка"] and clip.seq == seq


def test_get_clipboard_text_retries_open(monkeypatch):
    attempts = {"n": 0}

    def fake_open(hwnd):
        attempts["n"] += 1
        return 0

    monkeypatch.setattr(insert.user32, "OpenClipboard", fake_open)
    monkeypatch.setattr(insert.time, "sleep", lambda s: None)
    assert insert.get_clipboard_text() is None
    assert attempts["n"] == 8


# --- п.4: суррогатные пары -----------------------------------------------

def test_bmp_char_single_unit():
    assert insert._utf16_units("ж") == [ord("ж")]
    assert [i.union.ki.wScan for i in insert._char_inputs("ж")] == [ord("ж")]


def test_emoji_becomes_surrogate_pair():
    assert insert._utf16_units("😀") == [0xD83D, 0xDE00]
    inputs = insert._char_inputs("😀")
    assert [i.union.ki.wScan for i in inputs] == [0xD83D, 0xDE00]
    assert all(i.union.ki.dwFlags == insert.KEYEVENTF_UNICODE for i in inputs)


def test_type_sends_pair_in_one_call(monkeypatch):
    monkeypatch.setattr(insert.time, "sleep", lambda s: None)
    monkeypatch.setattr(insert, "_wait_modifiers_released", lambda *a, **k: True)
    batches: list[int] = []
    monkeypatch.setattr(insert, "_send", lambda *inputs: batches.append(len(inputs)) or len(inputs))
    assert insert._type("😀")
    assert 2 in batches  # обе половины пары одним вызовом


# --- п.5: WM_PASTE с таймаутом -------------------------------------------

def test_wm_paste_timeout_returns_false(monkeypatch):
    seen = {}

    def fake(hwnd, msg, wp, lp, flags, timeout, res):
        seen.update(msg=msg, flags=flags, timeout=timeout)
        return 0  # таймаут

    monkeypatch.setattr(insert.user32, "SendMessageTimeoutW", fake)
    assert insert._send_wm_paste(1234) is False
    assert seen["msg"] == insert.WM_PASTE
    assert seen["timeout"] == 500
    assert seen["flags"] & insert.SMTO_ABORTIFHUNG


def test_wm_paste_success(monkeypatch):
    monkeypatch.setattr(insert.user32, "SendMessageTimeoutW", lambda *a: 1)
    assert insert._send_wm_paste(1234) is True


def test_message_mode_timeout_keeps_clipboard(clip, monkeypatch):
    monkeypatch.setattr(insert, "focused_control", lambda: 1234)
    monkeypatch.setattr(insert, "_send_wm_paste", lambda hwnd: False)
    assert insert.insert_text("текст", mode="message") is False
    assert clip.text == "текст"       # не восстанавливаем: окно может вставить позже
    assert insert._chain is None


# --- п.6: GlobalFree ------------------------------------------------------

def test_globalfree_when_lock_fails(monkeypatch):
    freed: list[int] = []
    monkeypatch.setattr(insert.user32, "OpenClipboard", lambda h: 1)
    monkeypatch.setattr(insert.user32, "CloseClipboard", lambda: 1)
    monkeypatch.setattr(insert.user32, "EmptyClipboard", lambda: 1)
    monkeypatch.setattr(insert.kernel32, "GlobalAlloc", lambda f, n: 0xBEEF)
    monkeypatch.setattr(insert.kernel32, "GlobalLock", lambda h: None)
    monkeypatch.setattr(insert.kernel32, "GlobalFree", lambda h: freed.append(h) or 0)
    assert insert._write_clipboard("текст", private=False) is False
    assert freed == [0xBEEF]


def test_globalfree_when_setclipboarddata_fails(monkeypatch):
    freed: list[int] = []
    buf = (insert.ctypes.c_char * 64)()
    monkeypatch.setattr(insert.user32, "OpenClipboard", lambda h: 1)
    monkeypatch.setattr(insert.user32, "CloseClipboard", lambda: 1)
    monkeypatch.setattr(insert.user32, "EmptyClipboard", lambda: 1)
    monkeypatch.setattr(insert.user32, "SetClipboardData", lambda f, h: None)
    monkeypatch.setattr(insert.kernel32, "GlobalAlloc", lambda f, n: 0xBEEF)
    monkeypatch.setattr(insert.kernel32, "GlobalLock", lambda h: insert.ctypes.addressof(buf))
    monkeypatch.setattr(insert.kernel32, "GlobalUnlock", lambda h: 1)
    monkeypatch.setattr(insert.kernel32, "GlobalFree", lambda h: freed.append(h) or 0)
    assert insert._write_clipboard("текст", private=False) is False
    assert freed == [0xBEEF]


# --- п.7: приватность -----------------------------------------------------

def test_private_write_sets_privacy_formats(monkeypatch):
    names: list[str] = []
    buf = (insert.ctypes.c_char * 256)()
    monkeypatch.setattr(insert.user32, "OpenClipboard", lambda h: 1)
    monkeypatch.setattr(insert.user32, "CloseClipboard", lambda: 1)
    monkeypatch.setattr(insert.user32, "EmptyClipboard", lambda: 1)
    monkeypatch.setattr(insert.user32, "SetClipboardData", lambda f, h: h)
    monkeypatch.setattr(insert.kernel32, "GlobalAlloc", lambda f, n: 1)
    monkeypatch.setattr(insert.kernel32, "GlobalLock", lambda h: insert.ctypes.addressof(buf))
    monkeypatch.setattr(insert.kernel32, "GlobalUnlock", lambda h: 1)
    monkeypatch.setattr(insert, "_put_dword_format", lambda name, value: names.append(f"{name}={value}"))
    assert insert._write_clipboard("текст", private=True)
    assert names == [
        "ExcludeClipboardContentFromMonitorProcessing=0",
        "CanIncludeInClipboardHistory=0",
        "CanUploadToCloudClipboard=0",
    ]
    names.clear()
    assert insert._write_clipboard("текст", private=False)
    assert names == []


# --- п.8: флаг вставки и ожидание модификаторов --------------------------

def test_inserting_flag(monkeypatch):
    monkeypatch.setattr(insert, "_INSERT_TAIL_S", 0.0)
    assert not insert.is_inserting()
    with insert.inserting():
        assert insert.is_inserting()
        with insert.inserting():
            assert insert.is_inserting()
        assert insert.is_inserting()  # вложенный выход не снимает флаг
    assert not insert.is_inserting()


def test_inserting_flag_has_tail(monkeypatch):
    monkeypatch.setattr(insert, "_INSERT_TAIL_S", 60.0)
    with insert.inserting():
        pass
    assert insert.is_inserting()
    monkeypatch.setattr(insert, "_insert_until", 0.0)


def test_flag_raised_during_insert_text(clip, monkeypatch):
    monkeypatch.setattr(insert, "_INSERT_TAIL_S", 0.0)
    seen: list[bool] = []
    monkeypatch.setattr(insert, "_type", lambda t: seen.append(insert.is_inserting()) or True)
    insert.insert_text("текст", mode="type")
    assert seen == [True]
    assert not insert.is_inserting()


def test_flag_dropped_on_exception(monkeypatch):
    monkeypatch.setattr(insert, "_INSERT_TAIL_S", 0.0)
    with pytest.raises(RuntimeError):
        with insert.inserting():
            raise RuntimeError("сбой")
    assert not insert.is_inserting()


def test_wait_modifiers_returns_when_released(monkeypatch):
    states = iter([True, True, False])
    monkeypatch.setattr(insert, "_key_down", lambda vk: next(states, False) if vk == insert.VK_SHIFT else False)
    monkeypatch.setattr(insert.time, "sleep", lambda s: None)
    assert insert._wait_modifiers_released(1.0) is True


def test_wait_modifiers_gives_up_after_timeout(monkeypatch):
    monkeypatch.setattr(insert, "_key_down", lambda vk: vk == insert.VK_CONTROL)
    assert insert._wait_modifiers_released(0.03) is False


# --- guard ----------------------------------------------------------------

def test_guard_sentence_start_capital_not_proper():
    # LLM слила два предложения: «Как» больше не с заглавной, и это нормально.
    res = guard.check("Привет. Как дела?", "Привет, как дела?")
    assert res.ok, res.reason


def test_guard_real_proper_name_still_required():
    res = guard.check("Позвони вчера Диме Петрову", "Позвони вчера ему")
    assert not res.ok
    assert "Диме" in res.missing or "Петрову" in res.missing


def test_guard_proper_name_ok_when_moved_to_sentence_start():
    res = guard.check("Мы вчера встретились с Димой", "Вчера встретились. Дима был рад.".replace("Дима", "Димой"))
    assert res.ok, res.reason


def test_guard_partial_yo_loss_rejected():
    res = guard.check("Он ещё не пришёл", "Он еще не пришёл")
    assert not res.ok
    assert "ещё" in res.missing
    assert "ё" in res.reason


def test_guard_all_yo_loss_rejected():
    assert not guard.check("Всё идёт хорошо", "Все идет хорошо").ok


def test_guard_yo_kept_is_fine_and_case_insensitive():
    assert guard.check("Ещё один вопрос", "Ещё один вопрос.").ok
    assert guard.check("ещё один вопрос", "Ещё один вопрос.").ok


def test_guard_yo_word_dropped_entirely_is_not_loss():
    # самокоррекция выкинула слово целиком — это не подмена ё на е
    assert guard.check("нет ещё не надо, позвони завтра утром", "Позвони завтра утром.", min_ratio=0.2).ok


@pytest.mark.parametrize(
    "raw,cleaned",
    [
        ("это стоит 1 000 рублей", "Это стоит 1000 рублей."),
        ("это стоит 1000 рублей", "Это стоит 1 000 рублей."),
        ("в сумме 12 500 000 рублей", "В сумме 12500000 рублей."),
        ("ширина 3,5 метра", "Ширина 3.5 метра."),
        ("ширина 3.5 метра", "Ширина 3,5 метра."),
    ],
)
def test_guard_number_forms_equivalent(raw, cleaned):
    res = guard.check(raw, cleaned)
    assert res.ok, (res.reason, res.missing, res.invented)


def test_guard_changed_number_still_rejected():
    assert not guard.check("это стоит 1 000 рублей", "Это стоит 1 500 рублей.").ok
    assert not guard.check("ширина 3,5 метра", "Ширина 3,6 метра.").ok


def test_guard_two_numbers_not_glued():
    # «2024 100» — не разряды: первое число длиннее трёх цифр
    assert not guard.check("в 2024 году 100 человек", "В 2024100 году человек.").ok


def test_guard_growth_rejected():
    raw = "надо отправить отчёт сегодня"
    padded = raw + ", а также подготовить презентацию для руководства и созвониться с клиентами завтра утром"
    res = guard.check(raw, padded)
    assert not res.ok
    assert "разросся" in res.reason


def test_guard_normal_punctuation_growth_ok():
    assert guard.check("да", "Да.").ok
    assert guard.check("привет как дела", "Привет, как дела?").ok


def test_guard_max_ratio_is_configurable():
    raw = "надо отправить отчёт сегодня вечером"
    cleaned = "Надо отправить отчёт сегодня вечером, пожалуйста."
    assert guard.check(raw, cleaned, max_ratio=2.0).ok


# --- router ---------------------------------------------------------------

@pytest.mark.parametrize("text", ["Встреча в 3.5 часа", "Привет.", "Версия 3.5", "Дом который стоит на углу продаётся."])
def test_not_punctuated(text):
    assert not router.looks_punctuated(text)


@pytest.mark.parametrize(
    "text", ["Привет, как дела?", "Привет. Как дела?", "Дом, который стоит на углу, продаётся.", "Привет. Как дела"]
)
def test_punctuated(text):
    assert router.looks_punctuated(text)


def test_relative_clause_without_punctuation_goes_tight():
    d = router.decide("дом который стоит на углу продается")
    assert d.level == "llm_tight"


def test_relative_clause_with_single_period_still_tight():
    assert router.decide("Дом который стоит на углу продаётся.").level == "llm_tight"


def test_enum_markers_hyphenated_and_spoken():
    for phrase in ("во-первых надо", "Во-вторых это", "в-третьих тоже", "во вторых так"):
        assert router.ENUM_MARKERS.search(phrase), phrase


def test_potom_and_zatem_are_not_enumeration():
    assert not router.ENUM_MARKERS.search("потом позвоню ему")
    assert not router.ENUM_MARKERS.search("затем мы пошли домой")
    d = router.decide("потом я позвоню Диме и расскажу про встречу завтра утром")
    assert not d.enumeration and d.level == "rules"


def test_enumeration_still_goes_full_when_unpunctuated():
    raw = "во-первых проверить логи во-вторых обновить конфиг в-третьих перезапустить сервис сегодня вечером"
    d = router.decide(raw)
    assert d.enumeration and d.level == "llm_full"


def test_contrast_does_not_loosen_guard():
    d = router.decide("это не баг а фича и так задумано")
    assert d.corrections == 0
    assert d.bare_correction
    assert d.level == "llm_tight"  # к LLM всё равно идёт, но порог guard останется 0,45


def test_comma_contrast_is_plain():
    d = router.decide("это не баг, а фича")
    assert d.corrections == 0 and not d.bare_correction


@pytest.mark.parametrize(
    "raw",
    ["позвони Диме в среду нет в четверг".replace("нет ", "нет, "), "встреча в пять вернее в шесть", "в среду точнее в четверг", "я имею в виду четверг"],
)
def test_explicit_markers_count_as_corrections(raw):
    d = router.decide(raw)
    assert d.corrections >= 1 and d.level == "llm_tight"


# --- пробел после вставки -------------------------------------------------

def _capture_payload(monkeypatch):
    """Подменяет _paste и возвращает список текстов, дошедших до вставки."""
    seen: list[str] = []
    monkeypatch.setattr(insert, "_paste", lambda text, *a: seen.append(text) or insert._OK)
    return seen


def test_trailing_space_is_added_to_payload(clip, monkeypatch):
    seen = _capture_payload(monkeypatch)
    assert insert.insert_text("Привет", mode="paste", trailing_space=True) is True
    assert seen == ["Привет "]


def test_trailing_space_is_off_by_default(clip, monkeypatch):
    seen = _capture_payload(monkeypatch)
    assert insert.insert_text("Привет", mode="paste") is True
    assert seen == ["Привет"]


def test_trailing_space_survives_strip(clip, monkeypatch):
    """Пробел добавляется после обрезки, иначе strip() съел бы его."""
    seen = _capture_payload(monkeypatch)
    assert insert.insert_text("  Привет  \n", mode="paste", trailing_space=True) is True
    assert seen == ["Привет "]


def test_trailing_space_added_once(clip, monkeypatch):
    """Один пробел, а не два: в тексте уже есть хвостовой пробел."""
    seen = _capture_payload(monkeypatch)
    assert insert.insert_text("Привет ", mode="paste", trailing_space=True) is True
    assert seen == ["Привет "]


def test_trailing_space_goes_to_typed_path(clip, monkeypatch):
    seen: list[str] = []
    monkeypatch.setattr(insert, "_paste", lambda *a: insert._FAIL)
    monkeypatch.setattr(insert, "_type", lambda text: seen.append(text) or True)
    assert insert.insert_text("Привет", mode="auto", trailing_space=True) is True
    assert seen == ["Привет "]


def test_empty_text_gets_no_trailing_space(clip, monkeypatch):
    seen = _capture_payload(monkeypatch)
    assert insert.insert_text("   ", trailing_space=True) is False
    assert seen == []
