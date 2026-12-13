"""Дефолтная горячая клавиша — правый Alt.

Правый Ctrl на многих раскладках занят (переключение языка, меню IME), и
пользователь каждый раз перенастраивал клавишу после переустановки.
"""
from __future__ import annotations

import json

from dictum import config as cfg_mod
from dictum import hotkey


def test_default_hotkey_is_right_alt():
    assert cfg_mod.DEFAULT_CONFIG["ui"]["hotkey"] == "alt_r"


def test_default_hotkey_parses_and_has_a_virtual_code():
    spec = hotkey.HotkeySpec.parse(cfg_mod.DEFAULT_CONFIG["ui"]["hotkey"])
    assert spec.keys == ("alt_r",)
    assert hotkey.VK_CODES["alt_r"] == 0xA5


def test_old_config_without_hotkey_gets_right_alt(monkeypatch, tmp_path):
    """В старом config.json поля hotkey может не быть — получаем правый Alt."""
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"version": 1, "ui": {"tray": True}}), encoding="utf-8")
    monkeypatch.setattr(cfg_mod, "config_path", lambda: path)
    cfg = cfg_mod.load()
    assert cfg["ui"]["hotkey"] == "alt_r"
    assert cfg["ui"]["tray"] is True


def test_saved_hotkey_wins_over_the_default(monkeypatch, tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"version": 1, "ui": {"hotkey": "f9"}}), encoding="utf-8")
    monkeypatch.setattr(cfg_mod, "config_path", lambda: path)
    assert cfg_mod.load()["ui"]["hotkey"] == "f9"
