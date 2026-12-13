"""Обновление установленной копии: проверка версии, докачка по компонентам.

Зачем отдельный модуль. Установщик весит больше двух гигабайт, и почти весь
этот вес — веса моделей, которые от версии к версии не меняются. Скачивать их
на каждый выпуск бессмысленно: пользователь ждёт полчаса ради исправленной
запятой. Поэтому обновление идёт не установщиком, а компонентами:

  * ``app`` — сам ``dictum.exe`` и небольшие файлы ``_internal``;
  * ``runtime`` — тяжёлые библиотеки (torch, ctranslate2, onnxruntime, av…);
  * ``models`` — веса распознавания и пунктуации (около 1,7 ГБ).

У каждого компонента в манифесте есть ``id`` — хеш его содержимого. Клиент
сравнивает идентификаторы с тем, что уже установлено, и качает только
изменившиеся компоненты. Модели в обычном релизе не публикуются вовсе: их
``id`` меняется только вместе с самими весами, а обновлять их нечем — тогда
приложение честно говорит, что нужен установщик.

Как применяется. Заменить ``dictum.exe`` у работающей программы нельзя, файлы
заблокированы. Поэтому скачанное распаковывается в ``data/updates/<версия>``,
рядом пишется сценарий PowerShell, приложение закрывается, сценарий копирует
файлы с проверкой хешей и запускает программу заново. Если копирование не
удалось, сценарий возвращает резервные копии на место и пишет причину в журнал.

Модуль ничего не знает про интерфейс: прогресс отдаётся колбэком, а решение
«перезапускать сейчас или потом» принимает вызывающий.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from . import __version__

LOG = logging.getLogger(__name__)

SCHEMA = 1
APP_NAME = "dictum"
DEFAULT_MANIFEST_URL = (
    "https://github.com/aasaidov38/dictum/releases/latest/download/manifest.json"
)
# Компонент с моделями: в манифесте он есть, скачивать его нечем и не нужно.
MODELS = "models"
# Сколько ждать ответа сервера при проверке версии.
CHECK_TIMEOUT_S = 15
CHUNK = 1 << 20  # 1 МиБ: и для чтения ответа, и для подсчёта хеша
USER_AGENT = f"Dictum/{__version__} (+https://dictum.saidov.dev)"


class UpdateError(Exception):
    """Обновление невозможно; сообщение показывается пользователю как есть."""


# --- версии -----------------------------------------------------------------


def parse_version(value: str) -> tuple[int, ...]:
    """«0.2.10» -> (0, 2, 10); хвост после дефиса в сравнении не участвует.

    Сравнение числовое, а не строковое: иначе 0.2.10 оказалась бы старше 0.2.9.
    Предварительные версии (``0.3.0-beta1``) считаются равными 0.3.0 — для
    проверки обновлений этого достаточно, отдельного канала пре-релизов нет.
    """
    core = str(value or "").strip().lstrip("vV")
    core = core.split("-", 1)[0].split("+", 1)[0]
    parts: list[int] = []
    for piece in core.split("."):
        digits = "".join(char for char in piece if char.isdigit())
        parts.append(int(digits) if digits else 0)
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()  # 0.2.0 и 0.2 равны
    return tuple(parts)


def is_newer(candidate: str, current: str) -> bool:
    return parse_version(candidate) > parse_version(current)


def current_version() -> str:
    return str(__version__)


# --- пути -------------------------------------------------------------------


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def app_dir() -> Path:
    """Каталог установки: рядом с exe (в сборке) или корень репозитория."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def updates_dir() -> Path:
    from . import config as cfg_mod

    return cfg_mod.config_dir() / "updates"


def state_path() -> Path:
    return updates_dir() / "state.json"


def manifest_url(cfg: dict | None = None) -> str:
    """Откуда брать манифест: среда, настройки, затем адрес по умолчанию."""
    env = os.environ.get("DICTUM_UPDATE_MANIFEST")
    if env:
        return env
    if cfg:
        url = str((cfg.get("update") or {}).get("manifest_url") or "").strip()
        if url:
            return url
    return DEFAULT_MANIFEST_URL


# --- состояние --------------------------------------------------------------


def load_state() -> dict:
    """Что уже установлено. Битый файл не мешает: считаем, что ничего."""
    try:
        data = json.loads(state_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def save_state(state: dict) -> None:
    path = state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


# --- манифест ---------------------------------------------------------------


@dataclass(frozen=True)
class Component:
    """Один скачиваемый кусок релиза."""

    name: str
    ident: str
    url: str
    sha256: str
    bytes: int
    files: int

    @classmethod
    def from_json(cls, name: str, data: dict) -> Component:
        if not isinstance(data, dict):
            raise UpdateError(f"в манифесте испорчен компонент {name}")
        return cls(
            name=name,
            ident=str(data.get("id") or data.get("sha256") or ""),
            url=str(data.get("url") or ""),
            sha256=str(data.get("sha256") or "").lower(),
            bytes=int(data.get("bytes") or 0),
            files=int(data.get("files") or 0),
        )


@dataclass(frozen=True)
class Manifest:
    """Разобранный манифест релиза."""

    version: str
    published: str
    url: str
    notes: str
    components: dict[str, Component]
    files: tuple[dict, ...]
    models: dict
    installer: dict

    @classmethod
    def parse(cls, data: dict) -> Manifest:
        if not isinstance(data, dict):
            raise UpdateError("манифест обновления испорчен")
        schema = int(data.get("schema") or 0)
        if schema != SCHEMA:
            raise UpdateError(
                f"манифест несовместим (schema {schema}, нужен {SCHEMA}) — "
                "поставьте свежий установщик"
            )
        version = str(data.get("version") or "").strip()
        if not version:
            raise UpdateError("в манифесте нет версии")
        raw_components = data.get("components") or {}
        components = {
            name: Component.from_json(name, item)
            for name, item in raw_components.items()
            if isinstance(raw_components, dict)
        }
        files = tuple(item for item in (data.get("files") or []) if isinstance(item, dict))
        models = data.get("models") if isinstance(data.get("models"), dict) else {}
        installer = data.get("installer") if isinstance(data.get("installer"), dict) else {}
        return cls(
            version=version,
            published=str(data.get("published") or ""),
            url=str(data.get("url") or ""),
            notes=str(data.get("notes") or ""),
            components=components,
            files=files,
            models=models,
            installer=installer,
        )


def fetch_manifest(url: str | None = None, *, cfg: dict | None = None,
                   timeout: float = CHECK_TIMEOUT_S) -> Manifest:
    """Скачивает и разбирает манифест. Сеть и разбор — с понятными ошибками."""
    target = url or manifest_url(cfg)
    request = urllib.request.Request(
        target,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            raw = response.read(4 << 20)
    except urllib.error.HTTPError as e:
        raise UpdateError(f"сервер обновлений ответил {e.code}") from e
    except (urllib.error.URLError, OSError) as e:
        reason = getattr(e, "reason", e)
        raise UpdateError(f"нет связи с сервером обновлений: {reason}") from e
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise UpdateError("сервер обновлений вернул не JSON") from e
    if isinstance(data, dict) and str(data.get("app") or APP_NAME) != APP_NAME:
        raise UpdateError("манифест относится к другому приложению")
    return Manifest.parse(data)


# --- проверка и план --------------------------------------------------------


@dataclass
class UpdateInfo:
    """Результат проверки версии."""

    available: bool
    current: str
    remote: str = ""
    url: str = ""
    notes: str = ""
    published: str = ""
    components: dict[str, Component] = field(default_factory=dict)
    files: tuple[dict, ...] = ()
    models: dict = field(default_factory=dict)
    installer: dict = field(default_factory=dict)
    error: str = ""
    checked_at: str = ""

    @property
    def models_changed(self) -> bool:
        """Манифест описывает другие модели, чем установлены.

        Сравниваем только с записанным идентификатором: у чистой установки его
        нет, и «изменившимися» модели считать нельзя — иначе первая же проверка
        отправляла бы всех за установщиком на 2 ГБ, хотя веса на месте.
        """
        recorded = str(load_state().get("models") or "")
        ident = str(self.models.get("id") or "")
        return bool(recorded) and bool(ident) and ident != recorded


def check(cfg: dict | None = None, *, url: str | None = None,
          timeout: float = CHECK_TIMEOUT_S) -> UpdateInfo:
    """Сравнивает установленную версию с опубликованной. Никогда не бросает."""
    current = current_version()
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        manifest = fetch_manifest(url, cfg=cfg, timeout=timeout)
    except UpdateError as e:
        return UpdateInfo(available=False, current=current, error=str(e), checked_at=stamp)
    if not is_newer(manifest.version, current):
        return UpdateInfo(
            available=False,
            current=current,
            remote=manifest.version,
            checked_at=stamp,
        )
    return UpdateInfo(
        available=True,
        current=current,
        remote=manifest.version,
        url=manifest.url,
        notes=manifest.notes,
        published=manifest.published,
        components=manifest.components,
        files=manifest.files,
        models=manifest.models,
        installer=manifest.installer,
        checked_at=stamp,
    )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def local_files(info: UpdateInfo, root: Path | None = None) -> dict[str, str]:
    """Хеши файлов, о которых говорит манифест (только существующие)."""
    base = root or app_dir()
    result: dict[str, str] = {}
    for entry in info.files:
        rel = str(entry.get("path") or "")
        if not rel:
            continue
        path = base / rel
        try:
            if path.is_file():
                result[rel] = _sha256_file(path)
        except OSError:
            continue
    return result


@dataclass
class Plan:
    """Что именно качать и менять. Пустой список компонентов — обновлять нечего."""

    info: UpdateInfo
    components: list[Component] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    download_bytes: int = 0
    models_only: bool = False
    needs_installer: bool = False
    note: str = ""

    @property
    def items(self) -> int:
        return len(self.changed)

    @property
    def available(self) -> bool:
        return bool(self.components)


def plan_update(info: UpdateInfo, *, root: Path | None = None,
                force: bool = False) -> Plan:
    """Решает, какие компоненты надо скачать, и считает объём.

    Ключевая экономия: компонент с тем же ``id``, что записан после прошлого
    обновления, не скачивается вообще — даже если внутри него ничего не
    менялось годами (так ведут себя torch и модели).
    """
    if not info.available:
        return Plan(info=info, note="обновлений нет")
    base = root or app_dir()
    state = load_state()
    installed = {str(k): str(v) for k, v in (state.get("components") or {}).items()}
    local = local_files(info, base)

    components: list[Component] = []
    for name, component in info.components.items():
        if name == MODELS:
            continue
        same = installed.get(name) == component.ident and not force
        if same and not _files_present(info, name, base):
            same = False  # компонент записан, но файлы удалили — качаем заново
        if not same:
            components.append(component)

    changed = _changed_files(info, local, components)
    models_changed = info.models_changed
    needs_installer = models_changed and MODELS not in info.components
    note = ""
    if needs_installer:
        note = (
            "в новой версии другие веса моделей — их можно получить только "
            "установщиком (кнопка «Скачать установщик»)"
        )
    elif models_changed:
        note = "обновятся и веса моделей"
    return Plan(
        info=info,
        components=components,
        changed=changed,
        download_bytes=sum(c.bytes for c in components),
        models_only=not components and models_changed,
        needs_installer=needs_installer,
        note=note,
    )


def _files_present(info: UpdateInfo, component: str, base: Path) -> bool:
    for entry in info.files:
        if str(entry.get("component") or "") != component:
            continue
        rel = str(entry.get("path") or "")
        if rel and not (base / rel).is_file():
            return False
    return True


def _changed_files(info: UpdateInfo, local: dict[str, str],
                   components: list[Component]) -> list[str]:
    """Файлы из скачиваемых компонентов, которые на диске другие или нет их."""
    names = {component.name for component in components}
    changed: list[str] = []
    for entry in info.files:
        component = str(entry.get("component") or "")
        if component and component not in names:
            continue
        rel = str(entry.get("path") or "")
        if not rel:
            continue
        expected = str(entry.get("sha256") or "").lower()
        if not expected:
            changed.append(rel)
        elif local.get(rel) != expected:
            changed.append(rel)
    return changed


# --- скачивание -------------------------------------------------------------


def human_bytes(size: float) -> str:
    """«1,7 ГБ», «680 КБ» — для подписей в интерфейсе."""
    value = float(size or 0)
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if value < 1024 or unit == "ГБ":
            if unit == "Б":
                return f"{int(value)} Б"
            text = f"{value:.1f}".replace(".", ",")
            return f"{text} {unit}"
        value /= 1024
    return f"{value:.1f} ГБ"


def download(component: Component, dest: Path, on_progress: Callable[[int, int], None] | None = None,
             *, timeout: float = 60) -> Path:
    """Качает архив компонента с докачкой и проверкой SHA-256.

    Докачка важна: пользователь может закрыть ноутбук на середине, и начинать
    полтораста мегабайт заново обидно. Частичный файл лежит рядом с ``.part``.
    """
    if not component.url:
        raise UpdateError(f"у компонента {component.name} нет адреса для скачивания")
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    have = part.stat().st_size if part.exists() else 0
    if have and component.bytes and have >= component.bytes:
        part.unlink(missing_ok=True)
        have = 0
    headers = {"User-Agent": USER_AGENT}
    if have:
        headers["Range"] = f"bytes={have}-"
    request = urllib.request.Request(component.url, headers=headers)
    try:
        response = urllib.request.urlopen(request, timeout=timeout)  # noqa: S310
    except urllib.error.HTTPError as e:
        if e.code == 416:  # сервер не умеет докачку — начинаем заново
            part.unlink(missing_ok=True)
            return download(component, dest, on_progress, timeout=timeout)
        raise UpdateError(f"скачивание не удалось: сервер ответил {e.code}") from e
    except (urllib.error.URLError, OSError) as e:
        raise UpdateError(f"скачивание не удалось: {getattr(e, 'reason', e)}") from e
    mode = "ab" if have and response.status == 206 else "wb"
    if mode == "wb":
        have = 0
    total = component.bytes or int(response.headers.get("Content-Length") or 0) + have
    try:
        with response, part.open(mode) as fh:
            while True:
                block = response.read(CHUNK)
                if not block:
                    break
                fh.write(block)
                have += len(block)
                if on_progress is not None:
                    on_progress(have, total)
    except OSError as e:
        raise UpdateError(f"скачивание прервалось: {e}") from e
    if component.bytes and part.stat().st_size != component.bytes:
        raise UpdateError("скачанный файл не того размера — попробуйте ещё раз")
    digest = _sha256_file(part)
    if component.sha256 and digest != component.sha256:
        part.unlink(missing_ok=True)
        raise UpdateError("скачанный файл повреждён (не сошёлся SHA-256)")
    part.replace(dest)
    return dest


# --- распаковка и установка -------------------------------------------------


def _safe_name(name: str) -> str:
    """Внутренний путь архива: без абсолютных путей и «..» (zip-slip)."""
    clean = name.replace("\\", "/").lstrip("/")
    if not clean or clean.startswith("../") or "/../" in clean or clean.endswith("/.."):
        raise UpdateError(f"в архиве недопустимый путь: {name}")
    if ":" in clean.split("/", 1)[0]:
        raise UpdateError(f"в архиве абсолютный путь: {name}")
    return clean


def extract(archive: Path, dest: Path) -> list[str]:
    """Распаковывает архив компонента во временное дерево, проверяя пути."""
    dest.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    with zipfile.ZipFile(archive) as zf:
        for entry in zf.infolist():
            if entry.is_dir():
                continue
            rel = _safe_name(entry.filename)
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(entry) as src, target.open("wb") as out:
                shutil.copyfileobj(src, out, CHUNK)
            written.append(rel)
    return written


def _verify_staged(staging: Path, info: UpdateInfo, wanted: set[str]) -> list[str]:
    """Сверяет распакованное с манифестом. Возвращает список проблем."""
    problems: list[str] = []
    for entry in info.files:
        rel = str(entry.get("path") or "")
        if rel not in wanted:
            continue
        path = staging / rel
        if not path.is_file():
            problems.append(f"нет файла {rel}")
            continue
        expected = str(entry.get("sha256") or "").lower()
        if expected and _sha256_file(path) != expected:
            problems.append(f"не сошёлся хеш {rel}")
    return problems


def stage(plan: Plan, *, workdir: Path | None = None,
          on_progress: Callable[[str, int, int], None] | None = None) -> tuple[Path, list[str]]:
    """Качает и распаковывает компоненты. Возвращает дерево и список файлов.

    Прогресс приходит тройкой: (этап, сделано, всего). Этап — «download» или
    «unpack», чтобы интерфейс мог показать разные подписи.
    """
    if not plan.components:
        raise UpdateError("нечего скачивать")
    base = workdir or (updates_dir() / plan.info.remote)
    downloads = base / "downloads"
    tree = base / "tree"
    downloads.mkdir(parents=True, exist_ok=True)
    if tree.exists():
        shutil.rmtree(tree, ignore_errors=True)
    tree.mkdir(parents=True, exist_ok=True)

    total = plan.download_bytes or sum(c.bytes for c in plan.components)
    done = 0
    wanted: set[str] = set(plan.changed)
    for component in plan.components:
        archive = downloads / f"{component.name}.zip"
        offset = done
        download(
            component,
            archive,
            (lambda have, comp_total, off=offset: on_progress(
                "download", off + have, total)) if on_progress else None,
        )
        done = offset + (component.bytes or archive.stat().st_size)
        if on_progress:
            on_progress("download", done, total)
        on_progress and on_progress("unpack", done, total)
        extract(archive, tree)

    problems = _verify_staged(tree, plan.info, wanted)
    if problems:
        raise UpdateError("скачанное не совпало с манифестом: " + "; ".join(problems[:3]))
    return tree, plan.changed


# --- сценарий установки -----------------------------------------------------

INSTALL_SCRIPT = r"""# Установка обновления Dictum {version}.
# Запускается, когда приложение уже закрыто: иначе exe и библиотеки заблокированы.
$ErrorActionPreference = 'Stop'
$App    = '{app}'
$Base   = '{base}'
$Tree   = Join-Path $Base 'tree'
$Backup = Join-Path $Base 'backup'
$Log    = Join-Path $Base 'install.log'
$Report = Join-Path $Base 'install.json'

function Write-Log([string]$Text) {{
    $line = ('{{0:s}} {{1}}' -f (Get-Date), $Text)
    Add-Content -LiteralPath $Log -Value $line -Encoding utf8
}}

Start-Sleep -Milliseconds 400
# Ждём, пока закроется запущенная копия: пользователь мог нажать «Обновить»
# и не выйти сразу.
$deadline = (Get-Date).AddSeconds(120)
while ((Get-Process -Name dictum -ErrorAction SilentlyContinue) -and (Get-Date) -lt $deadline) {{
    Start-Sleep -Milliseconds 300
}}

# ConvertFrom-Json отдаёт массив одним объектом, поэтому @(...) вокруг пайпа
# давал ровно один элемент («файлов к замене: 1»): сценарий видел один
# «файл» с массивом путей и зависал. Присваиваем без @() и нормализуем.
# -Encoding UTF8 обязателен: в Windows PowerShell 5.1 Get-Content без него
# читает файл без BOM как ANSI и ломает кириллицу в путях («README-перенос.txt»).
$files = Get-Content -LiteralPath (Join-Path $Base 'files.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if ($files -isnot [array]) {{ $files = @($files) }}
$failed = @()
$done = 0
Write-Log ('файлов к замене: {{0}}' -f $files.Count)
foreach ($item in $files) {{
    $rel = [string]$item.path
    $src = Join-Path $Tree $rel
    $dst = Join-Path $App $rel
    $sum = [string]$item.sha256
    try {{
        if (Test-Path -LiteralPath $dst) {{
            $bak = Join-Path $Backup $rel
            New-Item -ItemType Directory -Force -Path (Split-Path -Parent $bak) | Out-Null
            Copy-Item -LiteralPath $dst -Destination $bak -Force
        }}
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dst) | Out-Null
        $attempt = 0
        while ($true) {{
            try {{
                Copy-Item -LiteralPath $src -Destination $dst -Force
                break
            }} catch {{
                $attempt++
                if ($attempt -ge 5) {{ throw }}
                Start-Sleep -Milliseconds 400
            }}
        }}
        if ($sum) {{
            $actual = (Get-FileHash -LiteralPath $dst -Algorithm SHA256).Hash.ToLower()
            if ($actual -ne $sum) {{ throw "не сошёлся хеш" }}
        }}
        $done++
    }} catch {{
        Write-Log ('ошибка на ' + $rel + ': ' + $_.Exception.Message)
        $failed += $rel
    }}
}}

if ($failed.Count -gt 0) {{
    Write-Log ('не удалось заменить файлов: {{0}} — возвращаю резервные копии' -f $failed.Count)
    foreach ($rel in $failed) {{
        $bak = Join-Path $Backup $rel
        if (Test-Path -LiteralPath $bak) {{
            Copy-Item -LiteralPath $bak -Destination (Join-Path $App $rel) -Force -ErrorAction SilentlyContinue
        }}
    }}
}}
@{{
    version = '{version}'
    replaced = $done
    failed = $failed
    finished = (Get-Date).ToString('o')
}} | ConvertTo-Json -Depth 3 | Set-Content -LiteralPath $Report -Encoding utf8

# Приложение запускаем в любом случае: без него пользователь останется
# с закрытой программой, а причину он увидит в настройках после старта.
$exe = Join-Path $App 'dictum.exe'
if (Test-Path -LiteralPath $exe) {{
    Start-Process -FilePath $exe -WorkingDirectory $App | Out-Null
}}
exit 0
"""


@dataclass
class Applied:
    """Итог подготовки установки."""

    version: str
    base: Path
    script: Path
    files: list[str]
    log: Path


def prepare_install(plan: Plan, tree: Path, changed: list[str], *, base: Path | None = None) -> Applied:
    """Готовит сценарий установки. Применять его можно только после выхода."""
    if not is_frozen():
        raise UpdateError(
            "приложение запущено из исходников — обновление ставится только на собранную копию"
        )
    if not changed:
        raise UpdateError("нет файлов, которые нужно заменить")
    root = app_dir()
    work = base or tree.parent
    work.mkdir(parents=True, exist_ok=True)
    manifest = [
        {"path": rel, "sha256": _expected_hash(plan.info, rel)} for rel in sorted(changed)
    ]
    # Только ASCII: сценарий читает этот файл в Windows PowerShell 5.1, а он
    # без -Encoding UTF8 декодирует UTF-8 без BOM как ANSI и ломает кириллицу.
    (work / "files.json").write_text(
        json.dumps(manifest, ensure_ascii=True, indent=1), encoding="utf-8"
    )
    script = work / "install.ps1"
    script.write_text(
        INSTALL_SCRIPT.format(
            version=plan.info.remote,
            app=str(root).replace("'", "''"),
            base=str(work).replace("'", "''"),
        ),
        encoding="utf-8-sig",
    )
    (work / "components.json").write_text(
        json.dumps(
            {
                "version": plan.info.remote,
                "components": {
                    name: plan.info.components[name].ident
                    for name in {component.name for component in plan.components}
                    if name in plan.info.components
                },
                "models": str(plan.info.models.get("id") or ""),
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    return Applied(
        version=plan.info.remote,
        base=work,
        script=script,
        files=changed,
        log=work / "install.log",
    )


def _expected_hash(info: UpdateInfo, rel: str) -> str:
    for entry in info.files:
        if str(entry.get("path") or "") == rel:
            return str(entry.get("sha256") or "").lower()
    return ""


def run_installer(applied: Applied) -> None:
    """Запускает сценарий установки отдельно от приложения и возвращается."""
    powershell = shutil.which("powershell") or shutil.which("pwsh")
    if not powershell:
        raise UpdateError("не нашёл PowerShell — обновитесь установщиком")
    creation = 0
    if os.name == "nt":  # новая группа процессов: сценарий переживёт наше закрытие
        creation = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
    subprocess.Popen(  # noqa: S603
        [
            powershell,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-WindowStyle",
            "Hidden",
            "-File",
            str(applied.script),
        ],
        creationflags=creation,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _latest_install_dir() -> Path | None:
    """Каталог последней установки: там install.json и components.json."""
    root = updates_dir()
    if not root.is_dir():
        return None
    found = sorted(
        (path.parent for path in root.glob("*/install.json")),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    return found[0] if found else None


def install_report(base: Path | None = None) -> dict:
    """Читает отчёт последней установки: что заменилось и что не вышло."""
    folder = base or _latest_install_dir()
    if folder is None:
        return {}
    path = folder / "install.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def mark_installed(version: str, components: dict[str, str], models_id: str = "") -> None:
    """Записывает, что установлено. Вызывается после успешного обновления."""
    state = load_state()
    state["version"] = version
    state["installed_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    merged = dict(state.get("components") or {})
    merged.update({str(k): str(v) for k, v in components.items()})
    state["components"] = merged
    if models_id:
        state["models"] = models_id
    save_state(state)


def confirm_installed() -> str:
    """При первом запуске после обновления закрывает цикл: пишет состояние.

    Установка идёт отдельным сценарием, когда приложение уже закрыто, поэтому
    записать состояние может только следующий его запуск. Возвращает версию,
    если она действительно совпала с установленной, иначе пустую строку.
    """
    report = install_report()
    if not report:
        return ""
    version = str(report.get("version") or "")
    if not version or parse_version(version) != parse_version(current_version()):
        return ""
    failed = report.get("failed") or []
    if failed:
        LOG.warning("обновление частично: не заменено файлов %d", len(failed))
    folder = _latest_install_dir()
    try:
        marker = json.loads(
            ((folder or updates_dir()) / "components.json").read_text(encoding="utf-8")
        )
    except (OSError, json.JSONDecodeError):
        marker = {}
    mark_installed(
        version,
        {str(k): str(v) for k, v in (marker.get("components") or {}).items()},
        str(marker.get("models") or ""),
    )
    cleanup()
    LOG.info("обновление до %s подтверждено", version)
    return version


def last_failure() -> str:
    """Причина неудачной установки, если она была в этот раз."""
    report = install_report()
    failed = report.get("failed") or []
    if not failed:
        return ""
    return "не удалось заменить: " + ", ".join(str(item) for item in failed[:5])


def cleanup(keep_last: int = 2) -> None:
    """Убирает отработанные распаковки. Свежий журнал остаётся для разбора сбоев."""
    root = updates_dir()
    if not root.is_dir():
        return
    dirs = sorted(
        (p for p in root.iterdir() if p.is_dir()),
        key=lambda p: (p.stat().st_mtime, p.name),
        reverse=True,
    )
    for old in dirs[keep_last:]:
        shutil.rmtree(old, ignore_errors=True)
    for leftover in root.glob("*.part"):
        leftover.unlink(missing_ok=True)


def free_bytes(path: Path | None = None) -> int:
    target = path or app_dir()
    try:
        return shutil.disk_usage(target).free
    except OSError:
        return 0


def ensure_space(plan: Plan, *, extra: float = 1.6) -> None:
    """Заранее проверяет место: распаковка занимает примерно в 1,6 раза больше."""
    need = int(plan.download_bytes * extra)
    have = free_bytes()
    if need and have and have < need:
        raise UpdateError(
            f"нужно около {human_bytes(need)} свободного места, а есть {human_bytes(have)}"
        )


# --- полный цикл для интерфейса --------------------------------------------


def update_now(cfg: dict | None = None, *, url: str | None = None,
               on_progress: Callable[[str, int, int], None] | None = None,
               force: bool = False) -> Applied:
    """Проверка, скачивание и подготовка установки одним вызовом.

    Возвращает готовый к запуску сценарий. Применение — дело вызывающего:
    сначала нужно закрыть приложение (или перезапустить его), потом вызвать
    ``run_installer``.
    """
    info = check(cfg, url=url)
    if info.error:
        raise UpdateError(info.error)
    if not info.available:
        raise UpdateError("установлена последняя версия")
    plan = plan_update(info, force=force)
    if plan.needs_installer:
        raise UpdateError(plan.note)
    if not plan.components:
        raise UpdateError("обновлять нечего: файлы уже совпадают с релизом")
    ensure_space(plan)
    tree, changed = stage(plan, on_progress=on_progress)
    applied = prepare_install(plan, tree, changed)
    LOG.info(
        "обновление %s готово: файлов %d, скачано %s",
        applied.version, len(applied.files), human_bytes(plan.download_bytes),
    )
    return applied
