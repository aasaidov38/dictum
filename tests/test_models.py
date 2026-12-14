"""Веса моделей: манифест, проверка наличия и установка из архива."""
from __future__ import annotations

import json
import importlib.util
from pathlib import Path
import zipfile

import pytest

from dictum import models

MAKE_MODELS = Path(__file__).resolve().parents[1] / "packaging" / "make_models.py"


def make_zip(path, entries):
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return path


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("DICTUM_HOME", str(tmp_path))
    return tmp_path


def test_manifest_parse_ok():
    m = models.ModelsManifest.parse({
        "version": "v1", "bytes": 10, "sha256": "AB" * 16,
        "urls": ["https://a/1.zip", " "], "files": [{"path": "models/x"}],
    })
    assert m.version == "v1"
    assert m.sha256 == "ab" * 16
    assert m.urls == ["https://a/1.zip"]
    assert m.files == [{"path": "models/x"}]


def test_manifest_tolerates_files_count():
    """Сборщик писал в files число — окно весов из-за этого висело навсегда."""
    m = models.ModelsManifest.parse({
        "version": "v1", "bytes": 10, "sha256": "ab" * 32,
        "urls": ["https://a/1.zip"], "files": 19,
    })
    assert m.files == []
    assert m.version == "v1"


def test_manifest_files_skips_junk():
    m = models.ModelsManifest.parse({
        "version": "v1", "bytes": 10, "sha256": "ab" * 32,
        "urls": ["https://a/1.zip"],
        "files": [{"path": "models/x"}, {"bytes": 5}, "строка", None],
    })
    assert m.files == [{"path": "models/x"}]


def test_manifest_bad_bytes_is_models_error():
    with pytest.raises(models.ModelsError):
        models.ModelsManifest.parse({
            "version": "v1", "bytes": "много", "sha256": "ab" * 32,
            "urls": ["https://a/1.zip"],
        })


@pytest.mark.parametrize("data", [
    {}, {"version": "v1"}, {"version": "v1", "bytes": 1, "sha256": "x"},
    {"version": "v1", "bytes": 1, "sha256": "x", "urls": []},
])
def test_manifest_parse_bad(data):
    with pytest.raises(models.ModelsError):
        models.ModelsManifest.parse(data)


def test_has_models_false_when_empty(home):
    assert models.has_models() is False
    assert models.installed_version() == ""


def test_install_from_archive_sets_version(home, tmp_path):
    archive = make_zip(tmp_path / "m.zip", {
        "models/gigaam/v2_ctc.ckpt": b"g",
        "models/whisper/models--x/snapshots/1/model.bin": b"w",
        "hf/hub/models--p/snapshots/1/model.safetensors": b"p",
    })
    manifest = models.ModelsManifest(version="v1", bytes=3, sha256="0" * 64,
                                     urls=["https://x"])
    version = models.install_from_archive(archive, manifest)
    assert version == "v1"
    assert models.has_models() is True
    assert models.installed_version() == "v1"
    data = json.loads((home / "models" / "version.json").read_text(encoding="utf-8"))
    assert data["sha256"] == "0" * 64
    assert models.models_size() > 0


def test_install_rejects_foreign_folder(home, tmp_path):
    archive = make_zip(tmp_path / "bad.zip", {"other/x.txt": b"x"})
    with pytest.raises(models.ModelsError):
        models.install_from_archive(archive)


def test_install_rejects_zip_slip(home, tmp_path):
    archive = make_zip(tmp_path / "slip.zip", {"models/../../evil.txt": b"x"})
    with pytest.raises(models.ModelsError):
        models.install_from_archive(archive)


def test_install_requires_all_dirs(home, tmp_path):
    archive = make_zip(tmp_path / "half.zip", {"models/gigaam/x": b"x"})
    with pytest.raises(models.ModelsError):
        models.install_from_archive(archive)


def test_manifest_url_override(home):
    assert models.manifest_url() == models.DEFAULT_MANIFEST
    cfg = {"models": {"manifest_url": "https://example/manifest.json"}}
    assert models.manifest_url(cfg) == "https://example/manifest.json"


def test_failed_later_keeps_reason():
    """Замыкание на переменную из except раньше падало и прятало ошибку."""
    from dictum.ui import models as ui_models

    dialog = ui_models.ModelsDialog.__new__(ui_models.ModelsDialog)
    seen = []
    dialog._post = lambda fn: fn()
    dialog._failed = lambda reason: seen.append(reason)
    dialog._failed_later("манифест весов не получен")
    assert seen == ["манифест весов не получен"]


def load_make_models():
    spec = importlib.util.spec_from_file_location("make_models", MAKE_MODELS)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_make_models_manifest_lists_files(tmp_path):
    make_models = load_make_models()
    package = tmp_path / "dictum"
    (package / "data" / "models" / "gigaam").mkdir(parents=True)
    (package / "data" / "hf").mkdir(parents=True)
    (package / "data" / "models" / "gigaam" / "v2_ctc.ckpt").write_bytes(b"g")
    (package / "data" / "hf" / "model.safetensors").write_bytes(b"p")

    _, manifest_path = make_models.build(package, "v1", tmp_path / "out")
    data = json.loads(manifest_path.read_text(encoding="utf-8"))

    assert isinstance(data["files"], list)
    assert {f["path"] for f in data["files"]} == {
        "models/gigaam/v2_ctc.ckpt", "hf/model.safetensors",
    }
    assert all(f["bytes"] == 1 for f in data["files"])
    # Такой манифест разбирается и без новых послаблений.
    parsed = models.ModelsManifest.parse(data)
    assert len(parsed.files) == 2
