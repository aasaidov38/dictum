"""Пайплайн: правила → (при необходимости) LLM → проверка → готовый текст."""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

from . import config as cfg_mod
from . import languages
from .cleanup import commands, guard, postformat, prompt, punctuate, router, rules
from .cleanup import glossary
from .providers import ChainResult, Profile, ProviderError, _request


@dataclass
class Result:
    raw: str
    text: str
    level: str = "rules"
    provider_id: str = ""
    model: str = ""
    guard_ok: bool = True
    guard_reason: str = ""
    notes: list[str] = field(default_factory=list)
    attempts: list[tuple[str, str]] = field(default_factory=list)
    punct_ms: float = 0.0
    punctuated: bool = False
    rules_ms: float = 0.0
    llm_ms: float = 0.0
    action: str = ""  # "delete_previous" — удалить слово из прошлой вставки
    commands: bool = False  # в расшифровке были голосовые команды

    @property
    def total_ms(self) -> float:
        return round(self.punct_ms + self.rules_ms + self.llm_ms, 1)

    def as_dict(self) -> dict:
        return {
            "raw": self.raw,
            "text": self.text,
            "level": self.level,
            "provider": self.provider_id,
            "model": self.model,
            "guard_ok": self.guard_ok,
            "guard_reason": self.guard_reason,
            "notes": self.notes,
            "punctuated": self.punctuated,
            "action": self.action,
            "ms": {"punct": round(self.punct_ms, 1), "rules": round(self.rules_ms, 1), "llm": round(self.llm_ms, 1), "total": self.total_ms},
        }


def process(
    raw: str,
    cfg: dict | None = None,
    *,
    use_llm: bool = True,
    app: str | None = None,
    terms: list[str] | None = None,
    style: str | None = None,
    screen_context: str | None = None,
) -> Result:
    """Главная функция: сырая расшифровка -> готовый текст."""
    cfg = cfg if cfg is not None else cfg_mod.load()
    raw = (raw or "").strip()
    res = Result(raw=raw, text="")
    if not raw:
        return res

    # Локальная пунктуация до правил: для текста без разметки (GigaAM) она снимает
    # повод звать LLM. Уже размеченный текст (Whisper) модель не видит.
    mode = str(cfg.get("cleanup", {}).get("punctuate", "auto"))
    work = raw
    pr = punctuate.apply(raw, mode)
    if pr.applied:
        work, res.punctuated, res.punct_ms = pr.text, True, pr.ms
    if pr.note and mode != "off":
        res.notes.append(pr.note)

    t0 = time.perf_counter()
    stats = rules.CleanStats()
    rules_text = rules.clean(work, stats=stats)
    res.rules_ms = (time.perf_counter() - t0) * 1000
    res.notes.extend(stats.notes)

    try:
        if _try_llm(work, rules_text, cfg, res, use_llm=use_llm, app=app, terms=terms,
                    style=style, screen_context=screen_context, guard_raw=raw,
                    rules_cut=stats.removed_corrections > 0):
            return res
    except Exception as e:
        res.notes.append(f"сбой LLM ({type(e).__name__}) — остались на правилах")

    res.level = "rules"
    res.text = _finish(_safe_rules(work, rules_text, res), cfg)
    return res


def translate_text(
    raw: str,
    cfg: dict | None = None,
    *,
    target: str = "en",
    app: str | None = None,
    style: str | None = None,
    terms: list[str] | None = None,
) -> Result:
    """Переводит диктовку на другой язык через LLM-профили.

    Без профиля (или без ключа/сети) вставляется исходный русский текст —
    молча терять речь нельзя, пользователь должен увидеть, что перевод не
    случился.
    """
    cfg = cfg if cfg is not None else cfg_mod.load()
    raw = (raw or "").strip()
    res = Result(raw=raw, text="")
    if not raw:
        return res
    mode = str(cfg.get("cleanup", {}).get("punctuate", "auto"))
    work = raw
    pr = punctuate.apply(raw, mode)
    if pr.applied:
        work, res.punctuated, res.punct_ms = pr.text, True, pr.ms
    if pr.note and mode != "off":
        res.notes.append(pr.note)
    t0 = time.perf_counter()
    stats = rules.CleanStats()
    rules_text = rules.clean(work, stats=stats)
    res.rules_ms = (time.perf_counter() - t0) * 1000
    res.notes.extend(stats.notes)

    code = languages.normalize(target)
    chain = cfg_mod.chain(cfg, "translate")
    if not chain:
        res.text = rules_text
        res.level = "rules"
        res.notes.append("перевод недоступен: нет LLM-профиля — вставлен исходный текст")
        return res
    system = prompt.SYSTEM_TRANSLATE
    user = prompt.build_translate_user(
        rules_text,
        target=languages.prompt_name(code),
        app=app,
        style=style,
        terms=terms or cfg.get("cleanup", {}).get("terms"),
    )
    t1 = time.perf_counter()
    try:
        chain_result = complete_chain(chain, system, user,
                                      max_tokens=max(400, int(len(rules_text) * 1.1)))
    finally:
        res.llm_ms = (time.perf_counter() - t1) * 1000
    res.attempts = chain_result.attempts
    if not chain_result.ok:
        res.text = rules_text
        res.level = "rules"
        res.notes.append("перевод недоступен — вставлен исходный текст")
        return res
    res.text = postformat.polish(chain_result.text)
    res.provider_id = chain_result.provider_id
    res.model = chain_result.model
    res.level = "translate"
    return res


def process_utterance(
    raw: str,
    cfg: dict | None = None,
    *,
    use_llm: bool = True,
    app: str | None = None,
    terms: list[str] | None = None,
    style: str | None = None,
    screen_context: str | None = None,
    translate: bool = False,
    target: str = "en",
) -> Result:
    """Диктовка целиком: команды форматирования, перевод или обычная чистка.

    Команды разбираются по сырой расшифровке, части между ними чистятся
    отдельно и склеиваются нужными переводами строк.
    """
    cfg = cfg if cfg is not None else cfg_mod.load()
    raw = (raw or "").strip()
    if translate:
        return translate_text(raw, cfg, target=target, app=app, style=style, terms=terms)
    parsed = commands.split(raw)
    if not parsed.has_commands:
        return process(raw, cfg, use_llm=use_llm, app=app, terms=terms, style=style,
                       screen_context=screen_context)

    result = Result(raw=raw, text="")
    base: Result | None = None
    out: list[str] = []
    buffer: list[str] = []
    saw_text = False
    delete_previous = False

    def merge(one: Result) -> None:
        nonlocal base
        if base is None:
            base = one
            return
        base.notes.extend(one.notes)
        base.punctuated = base.punctuated or one.punctuated
        base.punct_ms += one.punct_ms
        base.rules_ms += one.rules_ms
        base.llm_ms += one.llm_ms
        base.attempts.extend(one.attempts)
        if one.level != "rules" and base.level == "rules":
            base.level, base.provider_id, base.model = one.level, one.provider_id, one.model

    def flush() -> None:
        nonlocal buffer, saw_text
        text = " ".join(part.strip() for part in buffer if part.strip()).strip()
        buffer = []
        if not text:
            return
        saw_text = True
        one = process(text, cfg, use_llm=use_llm, app=app, terms=terms, style=style,
                      screen_context=screen_context)
        merge(one)
        if one.text:
            out.append(one.text)

    for token in parsed.tokens:
        if token.kind == "text":
            buffer.append(token.text)
        elif token.kind in (commands.NEWLINE, commands.PARAGRAPH):
            flush()
            out.append("\n" if token.kind == commands.NEWLINE else "\n\n")
        elif token.kind == commands.DELETE_WORD:
            flush()
            if not out:
                if not saw_text:
                    delete_previous = True
                continue
            stripped = commands.remove_last_word("".join(out))
            out = [stripped] if stripped else []
    flush()

    text = _tidy_layout("".join(out))
    if base is not None:
        result = base
        result.raw = raw
    result.text = text
    result.commands = True
    if not text and delete_previous and not saw_text:
        result.action = "delete_previous"
    return result


def _tidy_layout(text: str) -> str:
    """Убирает пробелы вокруг переводов строк и лишние пустые строки."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n[ \t]+", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip(" \t")


def _finish(text: str, cfg: dict) -> str:
    """Последние слои: английские термины -> словарь пользователя -> структура.

    Словарь пользователя идёт последним из замен: его решение — окончательное.
    Глоссарий может написать термин канонически («гитхаб» -> «GitHub»), и тогда
    своё написание не задать; поэтому сначала глоссарий, потом замены человека.
    Структура — совсем последней, чтобы регистр пункта не поехал после замены.
    """
    cleanup = cfg.get("cleanup", {})
    if cleanup.get("glossary", True):
        try:
            text = glossary.apply(text)
        except Exception:  # noqa: BLE001 - словарь не должен ломать вставку
            pass
    text = _fix_terms(text, cfg)
    if cleanup.get("structure", True):
        try:
            from .cleanup import structure as structure_mod

            text, _changed = structure_mod.structure(text)
        except Exception:  # noqa: BLE001 - структура не должна ломать вставку
            pass
    text = _expand_snippets(text, cfg)
    return text


def _expand_snippets(text: str, cfg: dict) -> str:
    """Сниппеты — последний слой: их текст не трогают ни правила, ни структура.

    Буфер обмена читаем только если какой-то сниппет его использует: иначе
    каждый вызов дёргал бы Win32 без нужды.
    """
    cleanup = cfg.get("cleanup", {})
    raw = cleanup.get("snippets") or {}
    if not raw or not text:
        return text
    try:
        from .cleanup import snippets as snippets_mod

        variables = snippets_mod.build_variables(name=str(cleanup.get("name") or ""))
        if any("{{clipboard" in str(value).lower() for value in raw.values()):
            try:
                from . import insert

                variables["clipboard"] = (insert.get_clipboard_text() or "")[
                    : snippets_mod.MAX_CLIPBOARD
                ]
            except Exception:  # noqa: BLE001 - без буфера сниппет просто пустой
                pass
        return snippets_mod.expand(text, raw, variables)
    except Exception:  # noqa: BLE001 - сниппеты не должны ломать вставку
        return text


def _fix_terms(text: str, cfg: dict) -> str:
    """Пользовательский словарь замен: «конфик» -> «конфиг», «жиры» -> «Jira».

    Распознаватель не знает терминов проекта, а словарь знает. Замены делаются
    по целым словам, чтобы не портить «конфигурацию».

    Словарь применяется после глоссария, поэтому кириллический ключ мог уже
    превратиться в латинское название («гитхаб» -> «GitHub»). Заменяем оба
    написания: и исходное, и каноническое — иначе своё написание не задать.
    """
    fixes = cfg.get("cleanup", {}).get("fixes") or {}
    if not fixes:
        return text
    # Каноническое написание подставляем, только когда глоссарий включён: иначе
    # пользователь его выключил, и латиница в тексте — не наше дело.
    translate = bool(cfg.get("cleanup", {}).get("glossary", True))
    for wrong, right in fixes.items():
        wrong = str(wrong or "").strip()
        if not wrong:
            continue
        forms = [wrong]
        if translate:
            try:
                canon = glossary.lookup(wrong.lower().replace("ё", "е"))
            except Exception:  # noqa: BLE001 - словарь не должен ломать вставку
                canon = None
            if canon and canon.lower() != wrong.lower():
                forms.append(canon)
        # Одна альтернация, а не два прохода: иначе замена, содержащая
        # каноническое название («гитхаб» -> «GitHub Actions»), попадала бы
        # под вторую замену и превращалась в «GitHub Actions Actions».
        alternation = "|".join(re.escape(form) for form in forms)
        pattern = rf"(?<![\w-])(?:{alternation})(?![\w-])"
        # Замена подставляется буквально: обратные слэши в ней не должны
        # читаться как ссылки на группы.
        text = re.sub(pattern, lambda _match: str(right), text, flags=re.IGNORECASE)
    return text


def _try_llm(raw: str, rules_text: str, cfg: dict, res: Result, *, use_llm: bool,
             app: str | None, terms: list[str] | None, style: str | None,
             screen_context: str | None, guard_raw: str | None = None,
             rules_cut: bool = False) -> bool:
    chain = cfg_mod.chain(cfg, "cleanup") if use_llm and cfg["cleanup"].get("enabled", True) else []
    decision = router.decide(raw, llm_available=bool(chain))
    protect = False
    if chain and res.punctuated and rules_cut and guard_raw is not None:
        # Правило «не X, а Y» срабатывает только при запятой, то есть на размеченном
        # тексте. Раньше для GigaAM такую оговорку решала LLM; пунктуация не должна
        # отдавать её правилам, которые просто вырезают кусок («не сегодня, а завтра»).
        orig = router.decide(guard_raw, llm_available=True)
        if orig.corrections or orig.bare_correction:
            decision, protect = orig, True
            res.notes.append("оговорка вырезана правилами после пунктуации — решает LLM")
    res.notes.append(f"маршрут: {decision.reason}")

    if decision.level == "rules" or not chain:
        return False

    # Правила уже справились: оставшихся проблем нет — не тратим вызов и время.
    if not protect and decision.level != "llm_full" and not router.needs_llm(raw, rules_text):
        res.notes.append("правила справились — LLM не понадобилась")
        return False

    system = prompt.SYSTEM_TIGHT if decision.level == "llm_tight" else prompt.SYSTEM_EDITOR
    user = prompt.build_user(raw, app=app, terms=terms or cfg["cleanup"].get("terms"), style=style,
                             screen_context=screen_context)

    t1 = time.perf_counter()
    try:
        chain_result = complete_chain(chain, system, user, max_tokens=max(400, int(len(raw) * 0.8)))
    finally:
        res.llm_ms = (time.perf_counter() - t1) * 1000
    res.attempts = chain_result.attempts

    if not chain_result.ok:
        res.notes.append("LLM недоступна — остались на правилах")
        return False

    # Самокоррекция законно сокращает текст втрое — в этом случае длину не проверяем.
    check = guard.check(guard_raw if guard_raw is not None else raw, chain_result.text, min_ratio=0.2 if decision.corrections else 0.45)
    if check.ok:
        res.text = _finish(postformat.polish(chain_result.text), cfg)
        res.provider_id = chain_result.provider_id
        res.model = chain_result.model
        res.level = decision.level
        return True

    res.guard_ok = False
    res.guard_reason = check.reason
    res.notes.append(f"ответ LLM отбракован: {check.reason}")
    return False


def complete_chain(profiles: list[Profile], system: str, user: str, *, max_tokens: int) -> ChainResult:
    # Проверяем причину завершения до извлечения текста из ответа провайдера.
    result = ChainResult()
    for p in profiles:
        for attempt in range(2):
            try:
                text = _complete(p, system, user, max_tokens)
                if text is None:
                    result.attempts.append((p.id, "ответ усечён по лимиту токенов"))
                    return result
                if not text:
                    raise ProviderError("пустой ответ модели", retryable=True)
                result.text = text
                result.provider_id = p.id
                result.model = p.model
                return result
            except ProviderError as e:
                result.attempts.append((p.id, str(e)))
                if e.retryable and attempt == 0:
                    time.sleep(1.0)
                    continue
                break
    return result


def _complete(p: Profile, system: str, user: str, max_tokens: int) -> str | None:
    if not p.base_url:
        raise ProviderError("не задан base_url")
    if not p.api_key and "localhost" not in p.base_url and "127.0.0.1" not in p.base_url:
        raise ProviderError("не задан API-ключ")

    payload = {
        "model": p.model,
        "max_tokens": max_tokens,
        "temperature": 0.2,
        "messages": [{"role": "user", "content": user}],
    }
    if p.kind == "anthropic":
        payload["system"] = system
        data = _request(p, "POST", "/v1/messages", payload)
        if data.get("stop_reason") == "max_tokens":
            return None
        blocks = data.get("content") or []
        return "".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()

    payload["messages"].insert(0, {"role": "system", "content": system})
    data = _request(p, "POST", "/chat/completions", payload)
    choice = data["choices"][0]
    if choice.get("finish_reason") == "length":
        return None
    return (choice["message"]["content"] or "").strip()


def _safe_rules(raw: str, rules_text: str, res: Result) -> str:
    """Правила тоже могут случайно съесть число — тогда отдаём сырой текст.

    Длину здесь почти не проверяем: самокоррекция законно сокращает фразу
    втрое, и отбраковывать такой результат нельзя.
    """
    check = guard.check(raw, rules_text, min_ratio=0.15)
    if not check.ok:
        res.guard_ok = False
        res.guard_reason = check.reason
        res.notes.append(f"правила отбракованы ({check.reason}) — отдан сырой текст")
        return raw
    return rules_text
