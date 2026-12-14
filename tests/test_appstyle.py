"""Профиль чистки по приложению: процесс важнее заголовка."""
from __future__ import annotations

import copy

from dictum import appstyle
from dictum import config as cfg_mod


def test_process_name_defines_category():
    assert appstyle.category("Telegram.exe") == appstyle.PERSONAL
    assert appstyle.category("code.exe") == appstyle.CODE
    assert appstyle.category("WindowsTerminal.exe") == appstyle.TERMINAL
    assert appstyle.category("thunderbird.exe") == appstyle.EMAIL
    assert appstyle.category("winword.exe") == appstyle.WORK


def test_unknown_process_falls_back_to_title():
    assert appstyle.category("", "Telegram — чат") == appstyle.PERSONAL
    assert appstyle.category("unknown.exe", "main.py - Visual Studio Code") == appstyle.CODE
    assert appstyle.category("unknown.exe", "Блокнот") == ""


def test_all_categories_have_default_styles():
    per_app = cfg_mod.DEFAULT_CONFIG["cleanup"]["per_app"]
    for cat in (appstyle.PERSONAL, appstyle.WORK, appstyle.EMAIL,
                appstyle.TERMINAL, appstyle.CODE):
        assert per_app[cat]["style"]
        assert cat in appstyle.LABELS


def test_style_comes_from_config_and_can_be_overridden():
    cfg = copy.deepcopy(cfg_mod.DEFAULT_CONFIG)
    assert appstyle.style_for(cfg, "telegram.exe")[0] == appstyle.PERSONAL
    cfg["cleanup"]["per_app"]["email"] = {"style": "своё письмо"}
    assert appstyle.style_for(cfg, "thunderbird.exe") == ("email", "своё письмо")


def test_title_fallback_keeps_terminal_style():
    cfg = copy.deepcopy(cfg_mod.DEFAULT_CONFIG)
    app, style = appstyle.style_for(cfg, "", "Windows Terminal — powershell")
    assert app == "terminal"
    assert "пунктуац" in style
