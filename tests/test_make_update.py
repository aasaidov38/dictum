import hashlib
import importlib.util
import json
import os
import zipfile
from pathlib import Path

from dictum.update import Manifest


SCRIPT = Path(__file__).resolve().parents[1] / "packaging" / "make_update.py"
SPEC = importlib.util.spec_from_file_location("make_update", SCRIPT)
make_update = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(make_update)
BASE_URL = "http://127.0.0.1:8000"


def write_files(root, files):
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


def generate(package, out, *options):
    make_update.main([
        "--package", str(package), "--version", "0.2.0", "--out", str(out), *options,
    ])
    return json.loads((out / "manifest.json").read_text(encoding="utf-8"))


def test_archives_and_manifest(tmp_path, capsys):
    package = tmp_path / "dist" / "dictum"
    out = package.parent / "update"
    groups = {
        "app": {"dictum.exe": b"app", "_internal/app.pyc": b"module"},
        "runtime": {"library.bin": b"x" * (5 * 1024 * 1024), "_internal/PIL/plugin.py": b"pil"},
        "models": {"data/models/weights.bin": b"weights", "data/hf/cache/model": b"hf"},
    }
    for files in groups.values():
        write_files(package, files)
    write_files(package, dict.fromkeys([
        "data/config.json", "data/updates/state.json", "data/dictum.log",
        "dictum-crash.log", "_internal/cache.tmp", "data/models/download.tmp",
    ], b"excluded"))
    installer_name = "Dictum-0.2.0-setup.exe"
    write_files(package.parent, {installer_name: b"setup"})
    manifest = generate(package, out, "--base-url", BASE_URL + "/")
    assert (manifest["schema"], manifest["app"], manifest["version"]) == (1, "dictum", "0.2.0")
    assert Manifest.parse(manifest).version == "0.2.0"
    assert manifest["installer"] == {
        "url": f"{BASE_URL}/{installer_name}", "bytes": 5,
        "sha256": hashlib.sha256(b"setup").hexdigest(),
    }
    assert {item["path"] for item in manifest["files"]} == groups["app"].keys() | groups["runtime"].keys()
    for item in manifest["files"]:
        content = groups[item["component"]][item["path"]]
        assert item["size"] == len(content)
        assert item["sha256"] == hashlib.sha256(content).hexdigest()

    for name in ("app", "runtime"):
        component = manifest["components"][name]
        archive = out / f"update-0.2.0-{name}.zip"
        assert component["url"] == f"{BASE_URL}/{archive.name}"
        assert component["bytes"] == archive.stat().st_size
        assert component["sha256"] == hashlib.sha256(archive.read_bytes()).hexdigest()
        assert component["files"] == len(groups[name])
        with zipfile.ZipFile(archive) as bundle:
            assert set(bundle.namelist()) == set(groups[name])
            assert {path: bundle.read(path) for path in bundle.namelist()} == groups[name]

    for name, files in groups.items():
        pairs = "\n".join(f"{path}:{hashlib.sha256(files[path]).hexdigest()}" for path in sorted(files))
        meta = manifest["models"] if name == "models" else manifest["components"][name]
        assert meta["id"] == hashlib.sha256(pairs.encode("utf-8")).hexdigest()
    assert set(manifest["models"]) == {"id", "bytes", "files"}
    assert manifest["models"]["bytes"] == 9
    assert manifest["models"]["files"] == 2
    previous = out / "manifest.json"
    for item in manifest["files"]:
        os.utime(package / item["path"], (1_700_000_000, 1_700_000_000))
    repeated = generate(package, out, "--base-url", BASE_URL, "--previous-manifest", str(previous))
    assert repeated["models"] == manifest["models"]
    assert {name: data["id"] for name, data in repeated["components"].items()} == {
        name: data["id"] for name, data in manifest["components"].items()
    }
    assert "совпало 2, новых 0, изменено 0" in capsys.readouterr().out


def test_optional_runtime_and_manifest_only(tmp_path):
    package, out = tmp_path / "dictum", tmp_path / "update"
    write_files(package, {"dictum.exe": b"app", "_internal/torch/small.py": b"runtime"})
    assert "runtime" in generate(package, out, "--base-url", BASE_URL)["components"]
    (package / "_internal/torch/small.py").unlink()
    manifest = generate(package, out, "--base-url", BASE_URL)
    assert set(manifest["components"]) == {"app"}
    assert not (out / "update-0.2.0-runtime.zip").exists()
    assert "installer" not in manifest
    assert manifest["models"] == {"id": hashlib.sha256(b"").hexdigest(), "bytes": 0, "files": 0}
    without_base_url = tmp_path / "manifest-only"
    manifest = generate(package, without_base_url)
    assert manifest["components"]["app"]["url"] == ""
    assert {path.name for path in without_base_url.iterdir()} == {"manifest.json"}
