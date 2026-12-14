"""Языки распознавания и перевода: коды, подписи для интерфейса и имена для промпта."""
from __future__ import annotations

# код: (подпись для интерфейса, название для промпта)
LANGUAGES: dict[str, tuple[str, str]] = {
    "ru": ("Русский", "Russian"),
    "en": ("Английский", "English"),
    "de": ("Немецкий", "German"),
    "fr": ("Французский", "French"),
    "es": ("Испанский", "Spanish"),
    "it": ("Итальянский", "Italian"),
    "pt": ("Португальский", "Portuguese"),
    "pl": ("Польский", "Polish"),
    "tr": ("Турецкий", "Turkish"),
    "uk": ("Украинский", "Ukrainian"),
    "kk": ("Казахский", "Kazakh"),
    "zh": ("Китайский", "Chinese"),
    "ja": ("Японский", "Japanese"),
    "ko": ("Корейский", "Korean"),
}

DEFAULT_TARGET = "en"


def label(code: str) -> str:
    """Подпись для интерфейса; незнакомый код возвращаем как есть."""
    code = (code or "").strip().lower()
    item = LANGUAGES.get(code)
    return item[0] if item else (code.upper() if code else "?")


def labels() -> dict[str, str]:
    return {code: item[0] for code, item in LANGUAGES.items()}


def prompt_name(code: str) -> str:
    """Название языка для промпта: «русский (Russian)»."""
    code = (code or "").strip().lower()
    item = LANGUAGES.get(code)
    if not item:
        return code or "английский"
    ru = item[0].lower()
    return f"{ru} ({item[1]})"


def normalize(code: str | None, default: str = DEFAULT_TARGET) -> str:
    code = (code or "").strip().lower()
    return code if code in LANGUAGES else default
