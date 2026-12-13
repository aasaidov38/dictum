"""Веса моделей: манифест, проверка наличия и установка из архива."""
from __future__ import annotations

import json
import zipfile

import pytest

from dictum import models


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
