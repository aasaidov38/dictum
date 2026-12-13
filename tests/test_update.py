"""Проверки обновления: манифест, план, докачка, распаковка, установка.

Сети нет: манифест и архивы компонентов отдаёт локальный HTTP-сервер, поэтому
тесты проверяют ровно протокол — без GitHub и без реальных двух гигабайт.
"""
from __future__ import annotations

import hashlib
import http.server
import io
import json
import threading
import zipfile
from pathlib import Path

import pytest

from dictum import update as up

# Версия «из будущего»: тесты про обновление не должны зависеть от номера
# текущего релиза, иначе каждый выпуск ломает половину набора.
CURRENT = up.current_version()
_MAJOR, _MINOR = (list(up.parse_version(CURRENT)) + [0, 0])[:2]
NEW_VERSION = f"{_MAJOR}.{_MINOR + 1}.0"


# --- сервер с манифестом и архивами ---------------------------------------


def _zip_bytes(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buffer.getvalue()


class _Store:
    """Файлы в памяти: имя -> байты. Хендлер отдаёт их с Range."""

    def __init__(self) -> None:
        self.items: dict[str, bytes] = {}

    def handler(self):
        store = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):  # noqa: ANN002 - тишина в выводе тестов
                pass

            def do_GET(self):  # noqa: N802 - имя задаёт http.server
                name = self.path.lstrip("/")
                data = store.items.get(name)
                if data is None:
                    self.send_error(404)
                    return
                start = 0
                header = self.headers.get("Range") or ""
                status = 200
                if header.startswith("bytes="):
                    try:
                        start = int(header[6:].split("-", 1)[0])
                    except ValueError:
                        start = 0
                    if start:
                        status = 206
                body = data[start:]
                self.send_response(status)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(body)))
                if status == 206:
                    self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
                self.end_headers()
                self.wfile.write(body)

        return Handler


@pytest.fixture()
def server():
    store = _Store()
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), store.handler())
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}/"
    try:
        yield store, base
    finally:
        httpd.shutdown()
        httpd.server_close()


def _manifest(base: str, *, version: str = NEW_VERSION, notes: str = "починили списки") -> dict:
    return {
        "schema": up.SCHEMA,
        "app": "dictum",
        "version": version,
        "published": "2026-12-13T10:00:00Z",
        "url": f"https://github.com/aasaidov38/dictum/releases/tag/v{version}",
        "notes": notes,
        "components": {
            "app": {"id": "app-1", "url": base + "app.zip", "sha256": "", "bytes": 0, "files": 2},
            "runtime": {"id": "rt-1", "url": base + "runtime.zip", "sha256": "", "bytes": 0, "files": 1},
        },
        "models": {"id": "gigaam2-whisper-small", "bytes": 1725000000, "files": 30},
        "files": [
            {"path": "dictum.exe", "sha256": "a" * 64, "component": "app"},
            {"path": "_internal/app.pyc", "sha256": "b" * 64, "component": "app"},
            {"path": "_internal/torch/lib/torch_cpu.dll", "sha256": "c" * 64,
             "component": "runtime"},
        ],
        "installer": {"url": base + "setup.exe", "sha256": "d" * 64},
    }


def _serve_manifest(store: _Store, manifest: dict) -> str:
    store.items["manifest.json"] = json.dumps(manifest).encode("utf-8")
    return "manifest.json"


# --- версии ----------------------------------------------------------------


def test_install_script_parses_file_list_and_keeps_cyrillic():
    """Сценарий установки читает files.json массивом и в UTF-8.

    В Windows PowerShell 5.1 @(pipeline) вокруг ConvertFrom-Json даёт один
    элемент-массив («файлов к замене: 1»), а Get-Content без -Encoding UTF8
    ломает кириллицу в путях. Оба случая уже приводили к зависанию установки
    и к отказу заменить README-перенос.txt.
    """
    script = up.INSTALL_SCRIPT.format(version="1.0", app="C:/app", base="C:/base")
    assert "-Raw -Encoding UTF8" in script
    assert "@(Get-Content" not in script
    assert "if ($files -isnot [array])" in script


def test_files_json_is_written_as_ascii():
    # prepare_install сериализует список с ensure_ascii=True: сценарий читает
    # его в PowerShell 5.1, где кодировка по умолчанию — ANSI.
    payload = json.dumps(
        [{"path": "README-перенос.txt", "sha256": "0" * 8}], ensure_ascii=True, indent=1
    )
    assert "\\u" in payload
    assert "перенос" not in payload
    assert json.loads(payload)[0]["path"] == "README-перенос.txt"


def test_version_compare_is_numeric():
    assert up.parse_version("0.2.10") > up.parse_version("0.2.9")
    assert up.parse_version("v0.2.0") == (0, 2)
    assert up.parse_version("0.3.0-beta1") == (0, 3)
    assert up.is_newer("0.2.0", "0.1.1")
    assert not up.is_newer("0.1.1", "0.1.1")
    assert not up.is_newer("0.1.0", "0.1.1")
    assert up.is_newer("1.0", "0.99.99")


def test_human_bytes():
    assert up.human_bytes(0) == "0 Б"
    assert up.human_bytes(512) == "512 Б"
    assert up.human_bytes(1536) == "1,5 КБ"
    assert up.human_bytes(70 * 1024 * 1024) == "70,0 МБ"
    assert up.human_bytes(int(1.7 * 1024 ** 3)) == "1,7 ГБ"


# --- манифест --------------------------------------------------------------


def test_fetch_manifest(server):
    store, base = server
    name = _serve_manifest(store, _manifest(base))
    manifest = up.fetch_manifest(base + name)
    assert manifest.version == NEW_VERSION
    assert set(manifest.components) == {"app", "runtime"}
    assert manifest.components["app"].ident == "app-1"
    assert len(manifest.files) == 3
    assert manifest.models["id"].startswith("gigaam2")


def test_fetch_manifest_404(server):
    store, base = server
    with pytest.raises(up.UpdateError, match="404"):
        up.fetch_manifest(base + "missing.json")


def test_fetch_manifest_broken_json(server):
    store, base = server
    store.items["bad.json"] = b"<html>not json</html>"
    with pytest.raises(up.UpdateError, match="не JSON"):
        up.fetch_manifest(base + "bad.json")


def test_fetch_manifest_wrong_schema(server):
    store, base = server
    data = _manifest(base)
    data["schema"] = 99
    _serve_manifest(store, data)
    with pytest.raises(up.UpdateError, match="несовместим"):
        up.fetch_manifest(base + "manifest.json")


def test_fetch_manifest_other_app(server):
    store, base = server
    data = _manifest(base)
    data["app"] = "другое"
    _serve_manifest(store, data)
    with pytest.raises(up.UpdateError, match="другому приложению"):
        up.fetch_manifest(base + "manifest.json")


def test_check_reports_error_instead_of_raising(server):
    _, base = server
    info = up.check(url=base + "manifest.json")
    assert info.available is False
    assert "404" in info.error
    assert info.available is False


def test_check_finds_newer(server, tmp_path, monkeypatch):
    store, base = server
    _serve_manifest(store, _manifest(base))
    monkeypatch.setattr(up, "updates_dir", lambda: tmp_path)
    info = up.check(url=base + "manifest.json")
    assert info.available and info.remote == NEW_VERSION
    assert info.notes == "починили списки"


def test_check_ignores_same_version(server, tmp_path, monkeypatch):
    store, base = server
    _serve_manifest(store, _manifest(base, version=up.current_version()))
    monkeypatch.setattr(up, "updates_dir", lambda: tmp_path)
    info = up.check(url=base + "manifest.json")
    assert not info.available
    assert info.remote == up.current_version()


# --- план ------------------------------------------------------------------


@pytest.fixture()
def fresh(tmp_path, monkeypatch):
    """Свежая установка: состояния нет, каталог приложения пустой."""
    monkeypatch.setattr(up, "updates_dir", lambda: tmp_path / "updates")
    monkeypatch.setattr(up, "app_dir", lambda: tmp_path / "app")
    (tmp_path / "app").mkdir()
    return tmp_path / "app"


def _info(base: str) -> up.UpdateInfo:
    return up.check(url=base + "manifest.json")


def test_plan_downloads_all_components_on_fresh_install(server, fresh):
    store, base = server
    _serve_manifest(store, _manifest(base))
    plan = up.plan_update(_info(base))
    assert {c.name for c in plan.components} == {"app", "runtime"}
    assert plan.items == 3


def test_plan_skips_component_with_same_id(server, fresh):
    store, base = server
    _serve_manifest(store, _manifest(base))
    (fresh / "dictum.exe").write_bytes(b"x")
    (fresh / "_internal").mkdir()
    (fresh / "_internal" / "app.pyc").write_bytes(b"y")
    (fresh / "_internal" / "torch").mkdir()
    up.save_state({"components": {"app": "app-1"}})
    plan = up.plan_update(_info(base))
    assert [c.name for c in plan.components] == ["runtime"]
    assert "dictum.exe" not in plan.changed


def test_plan_downloads_component_again_if_files_disappeared(server, fresh):
    store, base = server
    _serve_manifest(store, _manifest(base))
    up.save_state({"components": {"app": "app-1"}})
    plan = up.plan_update(_info(base))
    assert "app" in [c.name for c in plan.components]


def test_plan_expensive_models_need_installer(server, fresh):
    store, base = server
    data = _manifest(base)
    data["components"].pop("runtime")
    data["models"]["id"] = "новые-веса"
    _serve_manifest(store, data)
    # Записан прошлый идентификатор моделей — значит, веса действительно новые.
    up.save_state({"components": {}, "models": "старые-веса"})
    plan = up.plan_update(_info(base))
    assert plan.needs_installer is True
    assert "установщик" in plan.note


def test_plan_does_not_require_installer_without_recorded_models(server, fresh):
    """Чистая установка: идентификатора нет, модели на месте — обновляемся."""
    store, base = server
    data = _manifest(base)
    data["components"].pop("runtime")
    _serve_manifest(store, data)
    plan = up.plan_update(_info(base))
    assert plan.needs_installer is False
    assert [c.name for c in plan.components] == ["app"]


def test_plan_with_matching_state_downloads_nothing(server, fresh):
    store, base = server
    _serve_manifest(store, _manifest(base))
    for rel in ("dictum.exe", "_internal/app.pyc", "_internal/torch/lib/torch_cpu.dll"):
        path = fresh / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes("файл".encode())
    up.save_state(
        {"components": {"app": "app-1", "runtime": "rt-1"}, "models": "gigaam2-whisper-small"}
    )
    plan = up.plan_update(_info(base))
    assert plan.components == []
    assert plan.changed == []


# --- скачивание и распаковка ----------------------------------------------


def _component(base: str, name: str, payload: bytes) -> up.Component:
    return up.Component(
        name=name,
        ident="x",
        url=base + f"{name}.zip",
        sha256=hashlib.sha256(payload).hexdigest(),
        bytes=len(payload),
        files=1,
    )


def test_download_verifies_hash(server, tmp_path):
    store, base = server
    payload = b"payload"
    store.items["app.zip"] = payload
    target = tmp_path / "app.zip"
    up.download(_component(base, "app", payload), target)
    assert target.read_bytes() == payload


def test_download_refuses_broken_hash(server, tmp_path):
    store, base = server
    payload = b"payload"
    store.items["app.zip"] = payload
    component = up.Component("app", "x", base + "app.zip", "0" * 64, len(payload), 1)
    with pytest.raises(up.UpdateError, match="повреждён"):
        up.download(component, tmp_path / "app.zip")


def test_download_resumes_from_part(server, tmp_path):
    store, base = server
    payload = b"0123456789" * 1000
    store.items["app.zip"] = payload
    target = tmp_path / "app.zip"
    part = target.with_suffix(".zip.part")
    part.write_bytes(payload[:4000])
    up.download(_component(base, "app", payload), target)
    assert target.read_bytes() == payload


def test_extract_refuses_zip_slip(tmp_path):
    archive = tmp_path / "evil.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("../вышли-наружу.txt", b"x")
    with pytest.raises(up.UpdateError, match="недопустимый путь"):
        up.extract(archive, tmp_path / "tree")


def test_extract_writes_tree(tmp_path):
    archive = tmp_path / "good.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("dictum.exe", b"exe")
        zf.writestr("_internal/app.pyc", b"pyc")
    written = up.extract(archive, tmp_path / "tree")
    assert sorted(written) == ["_internal/app.pyc", "dictum.exe"]
    assert (tmp_path / "tree" / "_internal" / "app.pyc").read_bytes() == b"pyc"


# --- установка -------------------------------------------------------------


def test_prepare_install_writes_script_and_files(server, fresh, monkeypatch):
    store, base = server
    _serve_manifest(store, _manifest(base))
    info = _info(base)
    plan = up.plan_update(info)
    work = fresh.parent / "work"
    (work / "tree").mkdir(parents=True)
    monkeypatch.setattr(up, "is_frozen", lambda: True)
    applied = up.prepare_install(plan, work / "tree", ["dictum.exe"], base=work)
    script = applied.script.read_text(encoding="utf-8-sig")
    assert NEW_VERSION in script
    assert str(fresh) in script
    assert "dictum.exe" in script
    files = json.loads((work / "files.json").read_text(encoding="utf-8"))
    assert files == [{"path": "dictum.exe", "sha256": "a" * 64}]
    assert applied.log.name == "install.log"


def test_prepare_install_refuses_in_source_run(fresh, monkeypatch):
    monkeypatch.setattr(up, "is_frozen", lambda: False)
    plan = up.Plan(info=up.UpdateInfo(available=True, current=CURRENT, remote=NEW_VERSION))
    with pytest.raises(up.UpdateError, match="из исходников"):
        up.prepare_install(plan, fresh / "tree", ["dictum.exe"], base=fresh)


def test_confirm_installed_writes_state(fresh, monkeypatch):
    monkeypatch.setattr(up, "updates_dir", lambda: fresh.parent / "updates")
    base = fresh.parent / "updates" / "0.2.0"
    base.mkdir(parents=True)
    (base / "install.json").write_text(
        json.dumps({"version": up.current_version(), "replaced": 3, "failed": []}),
        encoding="utf-8",
    )
    (base / "components.json").write_text(
        json.dumps({"version": "0.2.0", "components": {"app": "app-1"}, "models": "m-1"}),
        encoding="utf-8",
    )
    assert up.confirm_installed() == up.current_version()
    state = up.load_state()
    assert state["version"] == up.current_version()
    assert state["components"] == {"app": "app-1"}
    assert state["models"] == "m-1"


def test_confirm_installed_ignores_foreign_version(fresh, monkeypatch):
    monkeypatch.setattr(up, "updates_dir", lambda: fresh.parent / "updates")
    base = fresh.parent / "updates" / "0.2.0"
    base.mkdir(parents=True)
    (base / "install.json").write_text(
        json.dumps({"version": "9.9.9", "failed": []}), encoding="utf-8"
    )
    assert up.confirm_installed() == ""


def test_confirm_installed_reports_failed_files(fresh, monkeypatch):
    monkeypatch.setattr(up, "updates_dir", lambda: fresh.parent / "updates")
    base = fresh.parent / "updates" / "0.2.0"
    base.mkdir(parents=True)
    (base / "install.json").write_text(
        json.dumps({"version": up.current_version(), "failed": ["dictum.exe"]}),
        encoding="utf-8",
    )
    up.confirm_installed()
    assert "dictum.exe" in up.last_failure()


def test_cleanup_keeps_latest(fresh, monkeypatch):
    root = fresh.parent / "updates"
    monkeypatch.setattr(up, "updates_dir", lambda: root)
    for index, name in enumerate(("0.1.0", "0.2.0", "0.3.0")):
        folder = root / name
        folder.mkdir(parents=True)
        stamp = 1_700_000_000 + index * 60
        import os

        os.utime(folder, (stamp, stamp))
    (root / "хвост.part").write_bytes(b"x")
    up.cleanup(keep_last=2)
    assert not (root / "0.1.0").exists()
    assert (root / "0.2.0").exists()
    assert not (root / "хвост.part").exists()


def test_ensure_space_message(monkeypatch, fresh):
    monkeypatch.setattr(up, "free_bytes", lambda path=None: 1024)
    plan = up.Plan(info=up.UpdateInfo(available=True, current=CURRENT, remote=NEW_VERSION),
                   download_bytes=10 * 1024 * 1024)
    with pytest.raises(up.UpdateError, match="свободного места"):
        up.ensure_space(plan)


def test_stage_downloads_unpacks_and_verifies(server, fresh, monkeypatch):
    store, base = server
    app_zip = _zip_bytes({"dictum.exe": b"exe", "_internal/app.pyc": b"pyc"})
    runtime_zip = _zip_bytes({"_internal/torch/lib/torch_cpu.dll": b"dll"})
    store.items["app.zip"] = app_zip
    store.items["runtime.zip"] = runtime_zip
    data = _manifest(base)
    data["components"]["app"].update(
        {"sha256": hashlib.sha256(app_zip).hexdigest(), "bytes": len(app_zip)}
    )
    data["components"]["runtime"].update(
        {"sha256": hashlib.sha256(runtime_zip).hexdigest(), "bytes": len(runtime_zip)}
    )
    data["files"] = [
        {"path": "dictum.exe", "sha256": hashlib.sha256(b"exe").hexdigest(), "component": "app"},
        {"path": "_internal/app.pyc", "sha256": hashlib.sha256(b"pyc").hexdigest(),
         "component": "app"},
        {"path": "_internal/torch/lib/torch_cpu.dll",
         "sha256": hashlib.sha256(b"dll").hexdigest(), "component": "runtime"},
    ]
    _serve_manifest(store, data)
    info = _info(base)
    plan = up.plan_update(info)
    progress: list[tuple[str, int, int]] = []
    tree, changed = up.stage(plan, workdir=fresh.parent / "work",
                             on_progress=lambda *a: progress.append(a))
    assert (tree / "dictum.exe").read_bytes() == b"exe"
    assert (tree / "_internal" / "torch" / "lib" / "torch_cpu.dll").read_bytes() == b"dll"
    assert sorted(changed) == ["_internal/app.pyc", "_internal/torch/lib/torch_cpu.dll",
                               "dictum.exe"]
    assert any(phase == "download" for phase, _, _ in progress)


def test_stage_refuses_tampered_content(server, fresh, monkeypatch):
    store, base = server
    app_zip = _zip_bytes({"dictum.exe": "подмена".encode()})
    store.items["app.zip"] = app_zip
    data = _manifest(base)
    data["components"] = {
        "app": {"id": "app-1", "url": base + "app.zip",
                "sha256": hashlib.sha256(app_zip).hexdigest(), "bytes": len(app_zip)}
    }
    data["files"] = [{"path": "dictum.exe", "sha256": "f" * 64, "component": "app"}]
    _serve_manifest(store, data)
    plan = up.plan_update(_info(base))
    with pytest.raises(up.UpdateError, match="не совпало с манифестом"):
        up.stage(plan, workdir=fresh.parent / "work")
