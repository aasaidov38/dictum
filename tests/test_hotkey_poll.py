from __future__ import annotations

import threading
from collections.abc import Iterator

import pytest

from dictum.hotkey import VK_CODES, HotkeyPoller, HotkeySpec, user32, vk_of


class KeyboardState:
    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._held: set[int] = set()
        self._samples = 0

    def get_async_key_state(self, vk: int) -> int:
        with self._changed:
            if vk == VK_CODES["esc"]:
                self._samples += 1
                self._changed.notify_all()
            return -0x8000 if vk in self._held else 1

    def hold(self, *keys: str, samples: int = 3) -> None:
        with self._changed:
            self._held = {vk_of(key) for key in keys}
            # Первый отсчёт мог начаться до смены состояния.
            target = self._samples + samples
            assert self._changed.wait_for(lambda: self._samples >= target, timeout=2)


@pytest.fixture
def keyboard(monkeypatch: pytest.MonkeyPatch) -> KeyboardState:
    state = KeyboardState()
    monkeypatch.setattr(user32, "GetAsyncKeyState", state.get_async_key_state)
    return state


@pytest.fixture
def poller(request: pytest.FixtureRequest, keyboard: KeyboardState) -> Iterator[tuple[HotkeyPoller, list[str]]]:
    events: list[str] = []
    spec = getattr(request, "param", HotkeySpec.parse("ctrl_r"))
    hotkey = HotkeyPoller(
        spec,
        lambda: events.append("start"),
        lambda: events.append("stop"),
        lambda: events.append("cancel"),
        interval=0.002,
    )
    hotkey.start()
    try:
        keyboard.hold()
        yield hotkey, events
    finally:
        hotkey.stop()


@pytest.mark.parametrize("poller", [HotkeySpec.parse("ctrl_r+f8")], indirect=True)
def test_hold(keyboard: KeyboardState, poller: tuple[HotkeyPoller, list[str]]) -> None:
    hotkey, events = poller
    keyboard.hold("ctrl_r")
    assert events == []
    keyboard.hold("ctrl_r", "f8")
    hotkey.start()
    keyboard.hold("ctrl_r", "f8")
    assert events == ["start"]
    keyboard.hold("ctrl_r")
    assert events == ["start", "stop"]


@pytest.mark.parametrize("poller", [HotkeySpec.parse("ctrl_r", mode="toggle")], indirect=True)
def test_toggle(keyboard: KeyboardState, poller: tuple[HotkeyPoller, list[str]]) -> None:
    _, events = poller
    keyboard.hold("ctrl_r")
    keyboard.hold()
    assert events == ["start"]
    keyboard.hold("ctrl_r")
    keyboard.hold()
    assert events == ["start", "stop"]


def test_escape_cancels(keyboard: KeyboardState, poller: tuple[HotkeyPoller, list[str]]) -> None:
    _, events = poller
    keyboard.hold("ctrl_r")
    keyboard.hold("ctrl_r", "esc")
    keyboard.hold("ctrl_r")
    assert events == ["start", "cancel"]
    keyboard.hold()
    keyboard.hold("ctrl_r")
    keyboard.hold()
    assert events == ["start", "cancel", "start", "stop"]


@pytest.mark.parametrize("poller", [HotkeySpec.parse("ctrl_r", max_hold_s=0.0)], indirect=True)
def test_max_hold(keyboard: KeyboardState, poller: tuple[HotkeyPoller, list[str]]) -> None:
    _, events = poller
    keyboard.hold("ctrl_r", samples=5)
    assert events == ["start", "stop"]
    keyboard.hold()
    keyboard.hold("ctrl_r", samples=5)
    assert events == ["start", "stop", "start", "stop"]


def test_stop_joins_thread(poller: tuple[HotkeyPoller, list[str]]) -> None:
    hotkey, _ = poller
    thread = hotkey._thread
    assert thread is not None and thread.is_alive()
    hotkey.stop()
    assert not thread.is_alive()
