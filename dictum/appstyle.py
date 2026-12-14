"""Профиль чистки по приложению, куда вставляется текст.

Категория определяется по имени процесса активного окна (надёжнее заголовка:
заголовок можно переименовать или он меняется вместе с документом), а если
процесс не знаком — по ключевым словам в заголовке. Стиль категории уходит
в промпт LLM, когда чистка всё равно вызывается.
"""
from __future__ import annotations

from pathlib import Path

PERSONAL = "personal"
WORK = "work"
EMAIL = "email"
TERMINAL = "terminal"
CODE = "code"

LABELS = {
    PERSONAL: "Личные сообщения",
    WORK: "Рабочие",
    EMAIL: "Почта",
    TERMINAL: "Терминал",
    CODE: "Код",
}

# Стиль по умолчанию. Его можно переписать в cleanup.per_app.<категория>.style.
DEFAULT_STYLES = {
    PERSONAL: "дружеский стиль, как в личном сообщении: короткие фразы, без канцелярита и списков",
    WORK: "деловой стиль: чётко и по делу, без разговорных словечек",
    EMAIL: "стиль письма: вежливо, законченными предложениями, без сокращений",
    TERMINAL: "только пунктуация, без переписывания",
    CODE: "только пунктуация, без переписывания",
}

# Имя процесса (exe) в нижнем регистре -> категория.
PROCESSES = {
    # мессенджеры
    "telegram.exe": PERSONAL,
    "whatsapp.exe": PERSONAL,
    "discord.exe": PERSONAL,
    "viber.exe": PERSONAL,
    "skype.exe": PERSONAL,
    "signal.exe": PERSONAL,
    "element.exe": PERSONAL,
    "messenger.exe": PERSONAL,
    "icq.exe": PERSONAL,
    "wechat.exe": PERSONAL,
    # рабочее и командное
    "slack.exe": WORK,
    "teams.exe": WORK,
    "ms-teams.exe": WORK,
    "zoom.exe": WORK,
    "winword.exe": WORK,
    "excel.exe": WORK,
    "powerpnt.exe": WORK,
    "onenote.exe": WORK,
    "notion.exe": WORK,
    # почта
    "outlook.exe": EMAIL,
    "olk.exe": EMAIL,
    "thunderbird.exe": EMAIL,
    "mailspring.exe": EMAIL,
    "thebat64.exe": EMAIL,
    "emclient.exe": EMAIL,
    # терминал
    "cmd.exe": TERMINAL,
    "powershell.exe": TERMINAL,
    "pwsh.exe": TERMINAL,
    "windowsterminal.exe": TERMINAL,
    "wt.exe": TERMINAL,
    "conhost.exe": TERMINAL,
    "mintty.exe": TERMINAL,
    "bash.exe": TERMINAL,
    # редакторы и IDE
    "code.exe": CODE,
    "cursor.exe": CODE,
    "windsurf.exe": CODE,
    "zed.exe": CODE,
    "idea64.exe": CODE,
    "pycharm64.exe": CODE,
    "webstorm64.exe": CODE,
    "goland64.exe": CODE,
    "clion64.exe": CODE,
    "rider64.exe": CODE,
    "androidstudio64.exe": CODE,
    "devenv.exe": CODE,
    "sublime_text.exe": CODE,
    "notepad++.exe": CODE,
    "gvim.exe": CODE,
    "neovide.exe": CODE,
}

# Запасной путь: если процесс не знаком, смотрим на заголовок окна.
TITLE_HINTS = {
    TERMINAL: ("cmd", "powershell", "windows terminal", "терминал", "mintty", "conhost", "pty"),
    CODE: ("visual studio", "vscode", "pycharm", "intellij", "sublime", "notepad++", "cursor"),
    EMAIL: ("outlook", "thunderbird", "почта", "новое письмо", "inbox"),
    PERSONAL: ("telegram", "whatsapp", "discord", "viber", "skype", "signal"),
    WORK: ("teams", "slack", "zoom", "word", "excel", "powerpoint"),
}


def category(process: str = "", title: str = "") -> str:
    """Категория приложения: по процессу, затем по заголовку. Пусто — не узнали."""
    name = Path(str(process or "").strip()).name.lower()
    if name in PROCESSES:
        return PROCESSES[name]
    low = (title or "").lower()
    for cat, keys in TITLE_HINTS.items():
        if any(key in low for key in keys):
            return cat
    return ""


def style_for(cfg: dict, process: str = "", title: str = "") -> tuple[str, str]:
    """(категория, стиль) для активного окна. Пусто — стиль не задан."""
    cat = category(process, title)
    if not cat:
        return "", ""
    style = str((cfg.get("cleanup", {}).get("per_app", {}).get(cat) or {}).get("style") or "")
    if not style:
        style = DEFAULT_STYLES.get(cat, "")
    return cat, style
