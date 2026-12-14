"""Конфигурация приложения: провайдеры, маршрутизация, портативные пути.

Файл лежит рядом с программой (портативный режим) либо в %APPDATA%/dictum.
Ключи в JSON не пишутся открытым текстом — только DPAPI-блок.
"""
from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path

from . import secure
from .providers import Profile

APP_NAME = "dictum"

# Готовые заготовки: адрес и способ авторизации. Модель выбирается в UI
# из живого списка /models, чтобы не протухать вместе с названиями.
PRESETS: list[dict] = [
    {
        "id": "polza",
        "label": "polza.ai",
        "kind": "openai",
        "base_url": "https://polza.ai/api/v1",
        "note": "российский агрегатор, OpenAI-совместимый; один ключ на все модели",
    },
    {
        "id": "gptunnel",
        "label": "gptunnel.ru",
        "kind": "openai",
        "base_url": "https://gptunnel.ru/v1",
        "note": "российский агрегатор, оплата картой РФ",
    },
    {
        "id": "deepseek",
        "label": "DeepSeek",
        "kind": "openai",
        "base_url": "https://api.deepseek.com/v1",
        "note": "напрямую, дешевле агрегатора, но нужна зарубежная карта",
    },
    {
        "id": "anthropic",
        "label": "Anthropic",
        "kind": "anthropic",
        "base_url": "https://api.anthropic.com",
        "note": "нативный протокол /v1/messages",
    },
    {
        "id": "openai",
        "label": "OpenAI",
        "kind": "openai",
        "base_url": "https://api.openai.com/v1",
        "note": "",
    },
    {
        "id": "openrouter",
        "label": "OpenRouter",
        "kind": "openai",
        "base_url": "https://openrouter.ai/api/v1",
        "note": "есть бесплатные модели с суффиксом :free",
    },
    {
        "id": "groq",
        "label": "Groq",
        "kind": "openai",
        "base_url": "https://api.groq.com/openai/v1",
        "note": "очень быстрый, щедрый бесплатный лимит",
    },
    {
        "id": "yandex",
        "label": "YandexGPT",
        "kind": "openai",
        "base_url": "https://llm.api.cloud.yandex.net/v1",
        "note": "OpenAI-совместимый шлюз, оплата картой РФ",
    },
    {
        "id": "ollama",
        "label": "Ollama (локально)",
        "kind": "openai",
        "base_url": "http://localhost:11434/v1",
        "note": "полностью офлайн, ключ не нужен",
    },
    {
        "id": "lmstudio",
        "label": "LM Studio (локально)",
        "kind": "openai",
        "base_url": "http://localhost:1234/v1",
        "note": "полностью офлайн, ключ не нужен",
    },
]

DEFAULT_CONFIG: dict = {
    "version": 1,
    "providers": [],  # [{id,label,kind,base_url,model,proxy,ca_bundle,enabled}]
    "keys": {},  # {provider_id: "dpapi:..."}
    "routing": {"cleanup": [], "structure": [], "translate": []},  # порядок id провайдеров
    "cleanup": {
        "enabled": True,
        "max_calls_per_day": 300,
        "terms": [],
        "fixes": {},
        # Сниппеты: «мой адрес» -> полный текст. Переменные {{date}}, {{time}},
        # {{clipboard}}, {{name}} и другие подставляет сам сниппет.
        "snippets": {},
        # Имя для переменной {{name}} в сниппетах.
        "name": "",
        # Встроенный словарь английских названий: «гитхаб» -> «GitHub»,
        # «докер» -> «Docker». Свои замены — в "fixes", они важнее.
        "glossary": True,
        # Перечисление из одного абзаца — в список с дефисами. Офлайн, без LLM.
        "structure": True,
        # Локальная расстановка знаков и заглавных до правил (для GigaAM, который отдаёт
        # голые слова): auto — если текст без разметки и модель на месте; off — не применять.
        "punctuate": "auto",
        "per_app": {
            "personal": {"style": "дружеский стиль, как в личном сообщении: короткие фразы, без канцелярита и списков"},
            "work": {"style": "деловой стиль: чётко и по делу, без разговорных словечек"},
            "email": {"style": "стиль письма: вежливо, законченными предложениями, без сокращений"},
            "terminal": {"style": "только пунктуация, без переписывания"},
            "code": {"style": "только пунктуация, без переписывания"},
        },
    },
    "translate": {
        # Отдельная горячая клавиша: говорите по-русски — вставляется перевод.
        # enabled выключает её, не стирая саму комбинацию.
        "enabled": False,
        "hotkey": "ctrl_r",
        "target": "en",  # код языка-цели, см. dictum.languages
    },
    "stt": {
        "engine": "auto",  # auto — GigaAM, при сбое откат на Whisper; gigaam / whisper — без откатов
        "language": "ru",
        "offline_only": True,
        "input_device": None,  # None = системный микрофон по умолчанию
        "whisper": {"model": "small", "device": "cpu", "compute_type": "int8", "beam_size": 1},
        "gigaam": {"model": "v2_ctc"},
    },
    "ui": {
        "hotkey": "alt_r",
        "hotkey_backend": "poll",
        "mode": "auto",  # auto — держать ИЛИ двойное нажатие; hold — только держать; toggle — нажал/нажал
        "tap_ms": 350,  # короче — одиночный тап, а не удержание
        "double_tap_ms": 450,  # окно ожидания второго нажатия
        "max_hold_s": 120,
        "insert_mode": "auto",  # auto | paste | type
        "paste_delay_ms": 150,
        "trailing_space": True,  # пробел после вставленной фразы
        "min_utterance_ms": 300,
        "language": "ru",
        "input_device": None,  # индекс микрофона; None = системный по умолчанию
        "tray": True,  # значок в трее
        "overlay": True,  # виджет поверх всех окон
        "widget_size": "compact",  # compact — вдвое меньше по площади; normal — прежний
        "autostart": False,  # запуск при входе в Windows
        "welcomed": False,  # окно настроек показано на первом запуске
        "sounds": True,  # писк старт/стоп/ошибка
    },
    "update": {
        # Проверка новой версии при старте: раз в сутки, молча, без модальных окон.
        "check_on_start": True,
        # Адрес манифеста обновления. Пусто — адрес по умолчанию (последний релиз).
        "manifest_url": "",
    },
    "history": {
        # История диктовок: текст, движок, длительность и WAV для повтора.
        "enabled": True,
        # Сколько последних записей хранить (старые удаляются вместе с аудио).
        "keep": 100,
    },
}


def config_dir() -> Path:
    override = os.environ.get("DICTUM_HOME")
    if override:
        return Path(override)
    # Портативный режим: рядом с exe есть папка data/
    exe_dir = Path(sys.executable).resolve().parent
    if (exe_dir / "data").is_dir() and not sys.executable.lower().endswith("python.exe"):
        return exe_dir / "data"
    return Path(os.environ.get("APPDATA", Path.home() / ".config")) / APP_NAME


def config_path() -> Path:
    return config_dir() / "config.json"


def _deep_merge(base: dict, patch: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load() -> dict:
    path = config_path()
    if not path.exists():
        return copy.deepcopy(DEFAULT_CONFIG)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return copy.deepcopy(DEFAULT_CONFIG)
    return _deep_merge(DEFAULT_CONFIG, data)


def save(cfg: dict) -> Path:
    d = config_dir()
    d.mkdir(parents=True, exist_ok=True)
    path = d / "config.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    return path


ENGINES = ("auto", "gigaam", "whisper")


def set_engine(cfg: dict, name: str) -> str:
    """Записывает stt.engine; неизвестное имя — ValueError."""
    name = (name or "").strip().lower()
    if name not in ENGINES:
        raise ValueError(f"движок должен быть одним из: {', '.join(ENGINES)}")
    cfg["stt"]["engine"] = name
    return name


def set_input_device(cfg: dict, index: int | None) -> None:
    """Записывает ui.input_device (None — системный по умолчанию).

    Старое stt.input_device сбрасывается: оно приоритетнее и молча
    перебивало бы выбор.
    """
    cfg["ui"]["input_device"] = index
    cfg["stt"]["input_device"] = None


def input_device(cfg: dict) -> int | str | None:
    """Выбранный микрофон. Индекс 0 допустим, поэтому без `or`."""
    dev = cfg.get("stt", {}).get("input_device")
    if dev is None:
        dev = cfg.get("ui", {}).get("input_device")
    return dev


def preset_by_id(pid: str) -> dict | None:
    for p in PRESETS:
        if p["id"] == pid:
            return p
    return None


def add_provider(cfg: dict, preset_id: str, *, key: str = "", model: str = "") -> dict:
    preset = preset_by_id(preset_id)
    if not preset:
        raise KeyError(f"нет заготовки {preset_id}")
    entry = {
        "id": preset["id"],
        "label": preset["label"],
        "kind": preset["kind"],
        "base_url": preset["base_url"],
        "model": model,
        "proxy": "",
        "ca_bundle": "",
        "enabled": True,
    }
    cfg["providers"] = [p for p in cfg["providers"] if p["id"] != entry["id"]]
    cfg["providers"].append(entry)
    if key:
        cfg["keys"][entry["id"]] = secure.encrypt_str(key)
    return entry


def get_profile(cfg: dict, provider_id: str) -> Profile | None:
    entry = next((p for p in cfg.get("providers", []) if p["id"] == provider_id), None)
    if not entry:
        return None
    try:
        key = secure.decrypt_str(cfg.get("keys", {}).get(provider_id, ""))
    except OSError:
        key = ""
    return Profile(
        id=entry["id"],
        label=entry.get("label") or entry["id"],
        kind=entry.get("kind", "openai"),
        base_url=entry.get("base_url", ""),
        model=entry.get("model", ""),
        api_key=key,
        proxy=entry.get("proxy", ""),
        ca_bundle=entry.get("ca_bundle", ""),
    )


def chain(cfg: dict, purpose: str = "cleanup") -> list[Profile]:
    """Порядок провайдеров на попытку: сначала явная маршрутизация, потом все включённые."""
    order = list(cfg.get("routing", {}).get(purpose, []))
    if not order:
        order = [p["id"] for p in cfg.get("providers", []) if p.get("enabled", True)]
    out: list[Profile] = []
    for pid in order:
        prof = get_profile(cfg, pid)
        if prof and prof.model:
            out.append(prof)
    return out
