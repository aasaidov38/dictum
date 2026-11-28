"""Провайдеры LLM: OpenAI-совместимые и Anthropic, с цепочкой фолбэков.

Только стандартная библиотека — чтобы приложение оставалось портативным
и не тянуло зависимости ради одного HTTP-запроса.
"""
from __future__ import annotations

import json
import socket
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

RETRY_STATUSES = {429, 500, 502, 503, 504, 529}


class ProviderError(Exception):
    def __init__(self, message: str, *, status: int | None = None, retryable: bool = False):
        super().__init__(message)
        self.status = status
        self.retryable = retryable


@dataclass
class Profile:
    """Один способ добраться до модели: агрегатор, вендор или локальный сервер."""

    id: str
    label: str = ""
    kind: str = "openai"  # openai | anthropic
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    timeout: float = 60.0
    proxy: str = ""
    ca_bundle: str = ""
    headers: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.base_url = (self.base_url or "").rstrip("/")
        if not self.label:
            self.label = self.id

    def public(self) -> dict:
        return {
            "id": self.id,
            "label": self.label,
            "kind": self.kind,
            "base_url": self.base_url,
            "model": self.model,
            "has_key": bool(self.api_key),
        }


def _opener(p: Profile) -> urllib.request.OpenerDirector:
    handlers: list[urllib.request.BaseHandler] = []
    if p.proxy:
        handlers.append(urllib.request.ProxyHandler({"http": p.proxy, "https": p.proxy}))
    if p.ca_bundle:
        ctx = ssl.create_default_context(cafile=p.ca_bundle)
        handlers.append(urllib.request.HTTPSHandler(context=ctx))
    return urllib.request.build_opener(*handlers)


def _request(p: Profile, method: str, path: str, payload: dict | None = None) -> dict:
    url = f"{p.base_url}{path}"
    headers = {"Content-Type": "application/json", "User-Agent": "dictum/0.1"}
    if p.kind == "anthropic":
        headers.update({"x-api-key": p.api_key, "anthropic-version": "2023-06-01"})
    else:
        headers["Authorization"] = f"Bearer {p.api_key}"
    headers.update(p.headers)

    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with _opener(p).open(req, timeout=p.timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", "replace")[:300]
        except Exception:  # noqa: BLE001
            pass
        raise ProviderError(f"HTTP {e.code}: {body}", status=e.code, retryable=e.code in RETRY_STATUSES) from e
    except urllib.error.URLError as e:
        raise ProviderError(f"сеть недоступна: {e.reason}") from e
    except socket.timeout as e:
        raise ProviderError("таймаут запроса") from e
    except json.JSONDecodeError as e:
        raise ProviderError(f"ответ не JSON: {e}") from e


def complete(
    p: Profile,
    system: str,
    user: str,
    *,
    max_tokens: int = 600,
    temperature: float = 0.2,
) -> str:
    """Один вызов модели. Бросает ProviderError при любой неудаче."""
    if not p.base_url:
        raise ProviderError("не задан base_url")
    if not p.api_key and "localhost" not in p.base_url and "127.0.0.1" not in p.base_url:
        raise ProviderError("не задан API-ключ")

    if p.kind == "anthropic":
        payload = {
            "model": p.model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "system": system,
            "messages": [{"role": "user", "content": user}],
        }
        data = _request(p, "POST", "/v1/messages", payload)
        blocks = data.get("content") or []
        return "".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()

    payload = {
        "model": p.model,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    data = _request(p, "POST", "/chat/completions", payload)
    try:
        return (data["choices"][0]["message"]["content"] or "").strip()
    except (KeyError, IndexError, TypeError) as e:
        raise ProviderError(f"неожиданный формат ответа: {str(data)[:200]}") from e


def list_models(p: Profile) -> list[str]:
    """Список моделей для выпадающего списка в настройках."""
    path = "/v1/models" if p.kind == "anthropic" else "/models"
    try:
        data = _request(p, "GET", path)
    except ProviderError:
        return []
    items = data.get("data") or data.get("models") or []
    out = []
    for item in items:
        if isinstance(item, str):
            out.append(item)
        elif isinstance(item, dict):
            mid = item.get("id") or item.get("name")
            if mid:
                out.append(str(mid))
    return sorted(set(out))


@dataclass
class ChainResult:
    text: str = ""
    provider_id: str = ""
    model: str = ""
    attempts: list[tuple[str, str]] = field(default_factory=list)  # (id, ошибка)

    @property
    def ok(self) -> bool:
        return bool(self.text)


def complete_chain(
    profiles: list[Profile],
    system: str,
    user: str,
    *,
    max_tokens: int = 600,
    temperature: float = 0.2,
    retries: int = 1,
) -> ChainResult:
    """Пробует профили по порядку. 429/5xx — повтор с паузой, остальное — сразу дальше."""
    result = ChainResult()
    for p in profiles:
        for attempt in range(retries + 1):
            try:
                text = complete(p, system, user, max_tokens=max_tokens, temperature=temperature)
                if not text:
                    raise ProviderError("пустой ответ модели", retryable=True)
                result.text = text
                result.provider_id = p.id
                result.model = p.model
                return result
            except ProviderError as e:
                result.attempts.append((p.id, str(e)))
                if e.retryable and attempt < retries:
                    time.sleep(1.0 + attempt)
                    continue
                break
    return result
