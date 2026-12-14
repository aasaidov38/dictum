"""Веса моделей: отдельная загрузка вместо установщика на два гигабайта.

Веса не меняются от версии к версии, поэтому лежат не в установщике, а в
отдельном архиве на нашем сервере (зеркало — GitHub Release). Приложение
проверяет, что веса на месте, и если нет — предлагает скачать один раз.

Манифест (JSON) описывает архив: версия набора, размер, SHA-256 и список
зеркал. Разбор и установка детерминированы и не требуют моделей — это важно,
чтобы первый запуск работал до загрузки.
"""
from __future__ import annotations

import json
import logging
import shutil
import tempfile
import urllib.error
import urllib.request
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from . import update

LOG = logging.getLogger("dictum.models")

# Основное зеркало — наш сервер, второе — GitHub Release с тем же архивом.
DEFAULT_MANIFEST = "https://dictum.saidov.dev/models/v1/manifest.json"
MODELS_VERSION_FILE = "version.json"
# Папки внутри архива и внутри data: распаковываем ровно их.
DIRS = ("models", "hf")


class ModelsError(RuntimeError):
    pass


def _manifest_files(raw) -> list[dict]:
    """Поле files в манифесте необязательно и когда-то бывало числом.

    Список путей нужен только для показа, качать по нему ничего не нужно.
    Раньше сборщик писал сюда количество файлов числом, и разбор падал с
    TypeError («int object is not iterable») — окно загрузки весов навсегда
    оставалось на «Получаю манифест…». Понимаем оба варианта, мусор пропускаем.
    """
    if not isinstance(raw, list):
        return []
    return [f for f in raw if isinstance(f, dict) and f.get("path")]


@dataclass
class ModelsManifest:
    version: str
    bytes: int
    sha256: str
    urls: list[str] = field(default_factory=list)
    files: list[dict] = field(default_factory=list)

    @classmethod
    def parse(cls, data: dict) -> ModelsManifest:
        if not isinstance(data, dict):
            raise ModelsError("манифест весов не объект")
        urls = [str(u) for u in (data.get("urls") or []) if str(u).strip()]
        if not urls and data.get("url"):
            urls = [str(data["url"])]
        version = str(data.get("version") or "").strip()
        sha = str(data.get("sha256") or "").lower().strip()
        try:
            size = int(data.get("bytes") or 0)
        except (TypeError, ValueError) as e:
            raise ModelsError("в манифесте неверный размер архива") from e
        if not version or not sha or not size or not urls:
            raise ModelsError("в манифесте не хватает версии, размера, sha256 или адреса")
        return cls(version=version, bytes=size, sha256=sha, urls=urls,
                   files=_manifest_files(data.get("files")))


def manifest_url(cfg: dict | None = None) -> str:
    if cfg:
        custom = str((cfg.get("models") or {}).get("manifest_url") or "").strip()
        if custom:
            return custom
    return DEFAULT_MANIFEST


def fetch_manifest(url: str | None = None, *, timeout: float = 30) -> ModelsManifest:
    target = url or DEFAULT_MANIFEST
    request = urllib.request.Request(target, headers={"User-Agent": update.USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            raw = response.read()
    except (urllib.error.URLError, OSError) as e:
        raise ModelsError(f"манифест весов не получен: {getattr(e, 'reason', e)}") from e
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ModelsError("манифест весов повреждён") from e
    return ModelsManifest.parse(data)


def data_dir() -> Path:
    from . import config as cfg_mod

    return cfg_mod.config_dir()


def installed_version() -> str:
    path = data_dir() / "models" / MODELS_VERSION_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""
    return str(data.get("version") or "")


def has_models() -> bool:
    """Есть ли на диске всё, без чего не поедет ни один движок.

    Проверяем по одному характерному файлу на модель: так дешевле, чем
    обходить сотни файлов кэша при каждом запуске.
    """
    root = data_dir()
    if not (root / "models" / "gigaam").is_dir():
        return False
    if not any((root / "models" / "whisper").glob("**/model.bin")):
        return False
    if not any((root / "hf").glob("**/model.safetensors")):
        return False
    return True


def models_size() -> int:
    total = 0
    root = data_dir()
    for name in DIRS:
        base = root / name
        if not base.is_dir():
            continue
        for path in base.rglob("*"):
            try:
                if path.is_file():
                    total += path.stat().st_size
            except OSError:
                continue
    return total


def _check_zip_names(archive: Path) -> None:
    with zipfile.ZipFile(archive) as zf:
        for entry in zf.infolist():
            if entry.is_dir():
                continue
            rel = entry.filename.replace("\\", "/").lstrip("/")
            if not rel or rel.startswith("../") or "/../" in rel or ":" in rel.split("/", 1)[0]:
                raise ModelsError(f"в архиве недопустимый путь: {entry.filename}")
            if rel.split("/", 1)[0] not in DIRS:
                raise ModelsError(f"в архиве лишняя папка: {entry.filename}")


def install_from_archive(archive: str | Path, manifest: ModelsManifest | None = None) -> str:
    """Распаковывает архив весов в data. Возвращает версию набора."""
    archive = Path(archive)
    if not archive.is_file():
        raise ModelsError(f"архив не найден: {archive}")
    _check_zip_names(archive)
    version = manifest.version if manifest else "local"
    root = data_dir()
    root.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".models-", dir=str(root)))
    try:
        with zipfile.ZipFile(archive) as zf:
            zf.extractall(staging)
        for name in DIRS:
            source = staging / name
            if not source.is_dir():
                raise ModelsError(f"в архиве нет папки {name}")
        # Сначала убираем старые папки, потом ставим новые: на Windows нельзя
        # переименовать поверх существующей папки.
        for name in DIRS:
            target = root / name
            if target.exists():
                shutil.rmtree(target, ignore_errors=False)
            (staging / name).replace(target)
        _write_version(root, version, manifest)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    LOG.info("веса установлены: %s", version)
    return version


def _write_version(root: Path, version: str, manifest: ModelsManifest | None) -> None:
    payload = {"version": version}
    if manifest is not None:
        payload["sha256"] = manifest.sha256
        payload["bytes"] = manifest.bytes
    (root / "models").mkdir(parents=True, exist_ok=True)
    (root / "models" / MODELS_VERSION_FILE).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def download_and_install(
    manifest: ModelsManifest | None = None,
    *,
    on_progress=None,
    cancel=None,
    mirrors: int = 3,
) -> str:
    """Скачивает архив с первого рабочего зеркала и ставит веса.

    ``on_progress(done, total)`` зовётся по ходу; ``cancel`` (threading.Event)
    прерывает загрузку между блоками.
    """
    manifest = manifest or fetch_manifest()
    root = data_dir()
    root.mkdir(parents=True, exist_ok=True)
    target = root / f"models-{manifest.version}.zip.part"
    errors: list[str] = []
    for url in manifest.urls[: max(1, mirrors)]:
        component = update.Component(
            name="models", ident=manifest.version, url=url,
            sha256=manifest.sha256, bytes=manifest.bytes, files=0,
        )
        try:
            update.download(
                component,
                target,
                lambda done, total: _progress(on_progress, done, total, cancel),
                timeout=120,
            )
        except update.UpdateError as e:
            errors.append(f"{url}: {e}")
            continue
        try:
            return install_from_archive(target, manifest)
        finally:
            target.unlink(missing_ok=True)
    raise ModelsError("веса не скачались: " + "; ".join(errors or ["нет зеркал"]))


def _progress(on_progress, done: int, total: int, cancel) -> None:
    if cancel is not None and cancel.is_set():
        raise update.UpdateError("загрузка отменена")
    if on_progress is not None:
        on_progress(done, total)


def prepare_local_archive(path: str | Path) -> str:
    """Установка из скачанного вручную архива (офлайн-вариант)."""
    return install_from_archive(path)
