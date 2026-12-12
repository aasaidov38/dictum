"""Подготовка манифеста и архивов обновления Dictum."""

import argparse
import hashlib
import json
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory


RELEASES = "https://github.com/aasaidov38/dictum/releases"
RUNTIME_MIN_SIZE = 5 * 1024 * 1024
RUNTIME_DIRS = {
    "torch", "ctranslate2", "onnxruntime", "av.libs", "numpy.libs",
    "torchaudio", "pil", "pydantic_core",
}


def classify(path, size):
    # Учитываем регистр Windows, сохраняя исходные имена в ZIP и манифесте.
    parts = path.lower().split("/")
    if parts[-1].endswith(".tmp") or parts[-1] == "dictum-crash.log":
        return None
    if parts[:2] in (["data", "config.json"], ["data", "updates"]):
        return None
    if len(parts) == 2 and parts[0] == "data" and parts[1].endswith(".log"):
        return None
    if len(parts) > 2 and parts[:2] in (["data", "models"], ["data", "hf"]):
        return "models"
    if parts[0] == "dictum.exe":
        return "app"  # точка входа: обновляется всегда, в «библиотеки» не уходит
    if size >= RUNTIME_MIN_SIZE or (
        len(parts) > 2 and parts[0] == "_internal" and parts[1] in RUNTIME_DIRS
    ):
        return "runtime"
    return "app"


def sha256_file(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def collect_files(package):
    groups = {"app": [], "runtime": [], "models": []}
    for source in sorted(package.rglob("*"), key=lambda path: path.as_posix()):
        if not source.is_file():
            continue
        path = source.relative_to(package).as_posix()
        size = source.stat().st_size
        component = classify(path, size)
        if component:
            groups[component].append({
                "path": path, "size": size, "sha256": sha256_file(source),
                "component": component,
            })
    return groups


def component_id(entries):
    # Перевод строки между парами входит в хеш, завершающего перевода строки нет.
    pairs = [f"{entry['path']}:{entry['sha256']}" for entry in entries]
    return hashlib.sha256("\n".join(sorted(pairs)).encode("utf-8")).hexdigest()


def file_metadata(path):
    return {"bytes": path.stat().st_size, "sha256": sha256_file(path)}


def print_summary(groups, components, previous):
    old_files = {}
    if previous is not None:
        old_files = {entry["path"]: entry["sha256"] for entry in previous["files"]}
    for name, entries in groups.items():
        size = sum(entry["size"] for entry in entries)
        summary = f"{name}: {size} байт, {len(entries)} файлов"
        if name in components and components[name]["url"]:
            summary += f", ZIP {components[name]['bytes']} байт"
        if previous is not None:
            if name == "models":
                same = component_id(entries) == (previous.get("models") or {}).get("id")
                summary += ", id совпал" if same else ", id изменился"
            else:
                new = sum(entry["path"] not in old_files for entry in entries)
                same = sum(old_files.get(entry["path"]) == entry["sha256"] for entry in entries)
                summary += f", совпало {same}, новых {new}, изменено {len(entries) - same - new}"
        print(summary)


def make_update(package, version, out, base_url="", previous_manifest=None):
    package, out = Path(package).resolve(), Path(out).resolve()
    if not package.is_dir():
        raise ValueError(f"Каталог пакета не найден: {package}")
    if out.is_relative_to(package):
        raise ValueError("Каталог результата должен находиться вне пакета")
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)+(?:[-+][A-Za-z0-9.+-]+)?", version):
        raise ValueError(f"Некорректная версия: {version}")
    base_url = base_url.rstrip("/")
    previous = None
    if previous_manifest is not None:
        previous = json.loads(Path(previous_manifest).read_text(encoding="utf-8"))
    groups = collect_files(package)
    models = groups["models"]
    components = {}
    manifest = {
        "schema": 1,
        "app": "dictum",
        "version": version,
        "published": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "url": f"{RELEASES}/tag/v{version}",
        "notes": "",
        "components": components,
        "models": {
            "id": component_id(models),
            "bytes": sum(entry["size"] for entry in models),
            "files": len(models),
        },
        "files": sorted(groups["app"] + groups["runtime"], key=lambda entry: entry["path"]),
    }

    installer_name = f"Dictum-{version}-setup.exe"
    for directory in (out, out.parent, package.parent):
        installer = directory / installer_name
        if installer.is_file():
            manifest["installer"] = {
                "url": f"{base_url}/{installer_name}" if base_url else "",
                **file_metadata(installer),
            }
            break

    out.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out) as temporary:
        staging = Path(temporary)
        archives = []
        for name in ("app", "runtime"):
            entries = groups[name]
            if name == "runtime" and not entries:
                continue
            component = {
                "id": component_id(entries), "url": "", "sha256": "",
                "bytes": 0, "files": len(entries),
            }
            if base_url:
                archive = staging / f"update-{version}-{name}.zip"
                with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED,
                                     strict_timestamps=False) as bundle:
                    for entry in entries:
                        bundle.write(package / entry["path"], entry["path"])
                component.update(file_metadata(archive), url=f"{base_url}/{archive.name}")
                archives.append(archive)
            components[name] = component
        staged_manifest = staging / "manifest.json"
        staged_manifest.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
        )
        for archive in archives:
            archive.replace(out / archive.name)
        if base_url and "runtime" not in components:
            # Убираем архив той же версии, если при повторной сборке runtime исчез.
            (out / f"update-{version}-runtime.zip").unlink(missing_ok=True)
        staged_manifest.replace(out / staged_manifest.name)

    print_summary(groups, components, previous)
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--base-url", default="")
    parser.add_argument("--previous-manifest", type=Path)
    args = parser.parse_args(argv)
    try:
        make_update(**vars(args))
    except (OSError, ValueError) as error:
        parser.exit(1, f"Ошибка: {error}\n")


if __name__ == "__main__":
    main()
