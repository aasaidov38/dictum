"""Автозапуск: команда и работа с реестром на подставном winreg.

Настоящий HKCU\\...\\Run тесты не трогают: запись туда зависит от прав процесса
(в песочнице агента она запрещена), а проверяем мы свою логику, а не Windows.
"""
import os
import sys
import types

import pytest

from dictum import autostart


class _Key:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeWinreg(types.SimpleNamespace):
    HKEY_CURRENT_USER = "HKCU"
    KEY_SET_VALUE = 2
    REG_SZ = 1

    def __init__(self):
        super().__init__()
        self.values = {}
        self.exists = False
        self.fail = False

    def OpenKey(self, root, path):
        if self.fail:
            raise PermissionError(5, "отказано в доступе")
        if path != autostart.RUN_KEY or not self.exists:
            raise FileNotFoundError(2, "ключ не найден")
        return _Key()

    def CreateKeyEx(self, root, path, reserved=0, access=0):
        if self.fail:
            raise PermissionError(5, "отказано в доступе")
        self.exists = True
        return _Key()

    def QueryValueEx(self, key, name):
        if name not in self.values:
            raise FileNotFoundError(2, "значение не найдено")
        return self.values[name], self.REG_SZ

    def SetValueEx(self, key, name, reserved, kind, value):
        self.values[name] = value

    def DeleteValue(self, key, name):
        if name not in self.values:
            raise FileNotFoundError(2, "значение не найдено")
        del self.values[name]


@pytest.fixture
def reg(monkeypatch):
    fake = FakeWinreg()
    monkeypatch.setitem(sys.modules, "winreg", fake)
    return fake


def test_command_is_quoted_and_runs_serve():
    cmd = autostart.command()
    assert cmd.startswith('"'), cmd
    assert cmd.endswith(' serve'), cmd


def test_command_points_at_this_install():
    cmd = autostart.command()
    if getattr(sys, "frozen", False):
        assert "dictum" in cmd.lower()
    else:
        assert "run_dictum.py" in cmd or "-m dictum" in cmd


def test_enabled_is_false_without_record(reg):
    assert autostart.enabled() is False
    assert autostart.current() == ""


def test_set_enabled_writes_this_command(reg):
    autostart.set_enabled(True)
    assert autostart.current() == autostart.command()
    assert autostart.enabled() is True


def test_set_enabled_off_removes_and_is_idempotent(reg):
    autostart.set_enabled(True)
    autostart.set_enabled(False)
    assert autostart.enabled() is False
    autostart.set_enabled(False)  # записи уже нет — не падает
    assert autostart.enabled() is False


def test_sync_follows_config(reg):
    autostart.sync({"ui": {"autostart": True}})
    assert autostart.enabled() is True
    autostart.sync({"ui": {"autostart": False}})
    assert autostart.enabled() is False


def test_sync_repairs_foreign_path(reg):
    """После переноса папки запись ведёт на несуществующий путь — sync это чинит."""
    reg.values[autostart.VALUE] = r'"C:\нет\такого\dictum.exe" serve'
    autostart.sync({"ui": {"autostart": True}})
    assert autostart.current() == autostart.command()


def test_sync_survives_locked_registry(reg):
    reg.fail = True
    autostart.sync({"ui": {"autostart": True}})  # предупреждение в журнал, без исключения
    assert autostart.enabled() is False


def test_set_enabled_reports_locked_registry(reg):
    reg.fail = True
    with pytest.raises(OSError):
        autostart.set_enabled(True)


@pytest.mark.skipif(os.name != "nt", reason="реестр есть только в Windows")
def test_winreg_module_name_is_the_real_one():
    """Подставной winreg живёт только внутри теста: вне его проверяем стандартный."""
    assert "winreg" not in sys.modules or sys.modules["winreg"].__name__ == "winreg"
