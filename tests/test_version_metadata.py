"""Согласованность версии: приложение, ресурс exe и установщик должны совпадать.

SignPath подписывает артефакт только при условии, что имя и версия продукта
одинаковы в каждой сборке и совпадают с тем, что заявлено в проекте. Расхождение
между `dictum.__version__`, ресурсом `dictum.exe` и `AppVersion` в установщике
ловится здесь, а не на ревью заявки.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

from dictum import __version__

ROOT = Path(__file__).resolve().parents[1]
VERSION_INFO = ROOT / "packaging" / "version_info.txt"
INSTALLER = ROOT / "packaging" / "installer.iss"
SPEC = ROOT / "dictum.spec"


def _load_version_info() -> dict:
    """Исполняет version_info.txt с заглушками вместо классов PyInstaller.

    Файл — обычный Python-литерал, и PyInstaller исполняет его через exec.
    Заглушки заодно проверяют, что файл остаётся синтаксически годным.
    """
    captured: dict[str, list] = {}

    def factory(kind: str):
        def build(*args, **kwargs):
            captured.setdefault(kind, []).append({"args": args, "kwargs": kwargs})
            return kwargs

        return build

    names = ("VSVersionInfo", "FixedFileInfo", "StringFileInfo", "StringTable",
             "StringStruct", "VarFileInfo", "VarStruct")
    namespace = {name: factory(name) for name in names}
    exec(VERSION_INFO.read_text(encoding="utf-8"), namespace)  # noqa: S102
    return captured


def _version_tuple(text: str) -> tuple[int, int, int, int]:
    parts = [int(p) for p in text.split(".")]
    return tuple((parts + [0, 0, 0, 0])[:4])  # type: ignore[return-value]


class TestVersionMetadata(unittest.TestCase):
    def test_resource_file_parses(self):
        captured = _load_version_info()
        self.assertIn("VSVersionInfo", captured)
        self.assertIn("FixedFileInfo", captured)

    def test_binary_version_matches_application(self):
        expected = _version_tuple(__version__)
        fixed = _load_version_info()["FixedFileInfo"][0]["kwargs"]
        self.assertEqual(tuple(fixed["filevers"]), expected)
        self.assertEqual(tuple(fixed["prodvers"]), expected)

    def test_product_and_file_version_strings_match(self):
        expected = __version__
        strings = [args[1] for item in _load_version_info().get("StringStruct", [])
                   for args in [item["args"]]
                   if args[0] in {"ProductVersion", "FileVersion"}]
        self.assertTrue(strings, "в version_info.txt нет ProductVersion/FileVersion")
        for value in strings:
            self.assertEqual(value, expected)

    def test_product_name_is_project_name(self):
        names = [args[1] for item in _load_version_info().get("StringStruct", [])
                 for args in [item["args"]] if args[0] == "ProductName"]
        self.assertTrue(names)
        for value in names:
            self.assertEqual(value, "Dictum")

    def test_installer_uses_same_version(self):
        source = INSTALLER.read_text(encoding="utf-8")
        found = re.search(r'#define\s+AppVersion\s+"([^"]+)"', source)
        self.assertIsNotNone(found, "в installer.iss нет AppVersion")
        self.assertEqual(found.group(1), __version__)

    def test_spec_embeds_version_resource(self):
        source = SPEC.read_text(encoding="utf-8")
        self.assertIn("version=os.path.join(ROOT, \"packaging\", \"version_info.txt\")",
                      source)


if __name__ == "__main__":
    unittest.main()
