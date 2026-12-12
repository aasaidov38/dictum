"""Тесты глоссария технических терминов (без аудио и моделей)."""
from __future__ import annotations

import pytest

from dictum.cleanup import glossary
from dictum.cleanup.glossary import GLOSSARY, apply, known_terms, lookup

REQUIRED = (
    "GitHub GitLab Bitbucket Git Python JavaScript TypeScript Java Kotlin Swift Rust Go C# C++ "
    "Docker Kubernetes Terraform Ansible Jenkins Jira Confluence Figma Notion Slack Telegram "
    "WhatsApp Zoom Discord YouTube Google Chrome Firefox Opera Windows Linux macOS Ubuntu Debian "
    "Bash PowerShell Postman GraphQL REST API SDK JSON YAML HTTP HTTPS URL HTML CSS SQL "
    "PostgreSQL MySQL SQLite MongoDB Redis Kafka RabbitMQ Elasticsearch Prometheus Grafana "
    "Sentry Nginx Apache Caddy Cloudflare AWS Azure S3 Lambda OpenAI ChatGPT GPT Claude "
    "Anthropic DeepSeek PyTorch TensorFlow Pandas NumPy FastAPI Django Flask React Vue Angular "
    "npm pip PyInstaller Trello Miro Steam Excel Word PowerPoint Outlook Teams SharePoint 1С "
    "Wildberries Ozon Avito VK Habr Reddit Twitter Facebook Instagram TikTok LinkedIn Spotify OBS"
).split() + ["VS Code", "Visual Studio", "IntelliJ IDEA", "Sublime Text", "Google Cloud",
             "Hugging Face", "Node.js", "Inno Setup", "Stack Overflow"]


@pytest.mark.parametrize("src, expected", [
    ("открой гитхаб", "открой GitHub"),
    ("мы используем докер", "мы используем Docker"),
    ("пришли жсон", "пришли JSON"),
    ("напиши на питоне", "напиши на Python"),
    ("настрой нжинкс", "настрой Nginx"),
    ("подними постгрес", "подними PostgreSQL"),
    ("открой фигму", "открой Figma"),
])
def test_simple_replacement(src, expected):
    assert apply(src) == expected


@pytest.mark.parametrize("src, expected", [
    ("залей на гит хаб", "залей на GitHub"),
    ("открой гугл хром", "открой Google Chrome"),
    ("это джава скрипт", "это JavaScript"),
    ("тайп скрипт лучше", "TypeScript лучше"),
    ("чат жпт ответил", "ChatGPT ответил"),
    ("посмотри на стек оверфлоу", "посмотри на Stack Overflow"),
    ("это фаст апи", "это FastAPI"),
    ("ван эс настроен", "1С настроен"),
])
def test_multiword(src, expected):
    assert apply(src) == expected


def test_hyphenated():
    assert apply("залей на гит-хаб") == "залей на GitHub"
    assert apply("зайди в тик-ток") == "зайди в TikTok"
    assert apply("докер-контейнер") == "Docker-контейнер"


@pytest.mark.parametrize("src, expected", [
    ("я в гитхабе", "я в GitHub"),
    ("запусти докером", "запусти Docker"),
    ("конфиг кубернетеса", "конфиг Kubernetes"),
    ("в телеграме", "в Telegram"),
    ("в ноде и в ноду", "в Node.js и в Node.js"),
])
def test_case_endings(src, expected):
    assert apply(src) == expected


def test_punctuation_and_case_preserved():
    assert apply("скажи гитхаб, потом докер.") == "скажи GitHub, потом Docker."
    assert apply("Привет! Открой Гитхаб (быстро)?") == "Привет! Открой GitHub (быстро)?"
    assert apply("Первая строка.\nВторая: докер") == "Первая строка.\nВторая: Docker"


def test_latin_untouched():
    for s in ("GitHub", "open API and JSON", "docker compose up", "Node.js 20", "S3 bucket"):
        assert apply(s) == s


def test_whole_words_only():
    assert apply("конфигурация сервера") == "конфигурация сервера"
    assert apply("гитарист") == "гитарист"
    assert apply("докеры") == "Docker"  # окончание «ы» допустимо
    assert apply("докербот") == "докербот"


@pytest.mark.parametrize("text", [
    "сегодня хорошая погода и мы пойдём гулять",
    "в оперу мы не пошли, купили билеты на телеграмму",
    "мой мир и моя соль, пойдём го гулять",
    "нужна справка из банка и кофе без сахара",
    "конфигурация и конфиг лежат в папке",
    "работа над проектом идёт по плану, срок до пятницы",
    "жира нет, а вот хромая лошадь есть",
    "вчера смотрел фильм с Джейсоном Стэтхэмом",
    "найди НОД двух чисел",
    "в комнате стоял запах озона",
    "надо купить редис и зелень",
])
def test_ordinary_russian_words_intact(text):
    assert apply(text) == text


def test_short_terms_exact_only():
    assert apply("го") == "го"
    assert apply("эс три") == "S3"
    assert apply("голанг") == "Go"
    assert apply("вк") == "VK"
    assert apply("вка") == "вка"  # окончания к коротким не применяем
    assert apply("1с") == "1С"
    # «нод» — это ещё и НОД, и родительный падеж от «нода»: замены нет.
    assert apply("нод") == "нод"
    assert apply("нода") == "Node.js"
    assert apply("нодой") == "Node.js"


def test_fuzzy_match_long_single_word():
    assert apply("кубернейтес") == "Kubernetes"
    assert apply("дженкинзз") == "Jenkins"


def test_multiword_is_exact_only():
    # Многословный вариант с опечаткой не ловится нечётко: остаётся только «гит».
    assert apply("гит хабб") == "Git хабб"


def test_idempotent():
    samples = [
        "скажи гитхаб, потом докер.",
        "залей на гит-хаб и открой гугл хром",
        "ван эс, эс три, голанг, вк",
        "в ноде и в гитхабе, чат жпт, кубернейтес",
        "обычный русский текст без терминов",
    ]
    for s in samples:
        once = apply(s)
        assert apply(once) == once


def test_empty_and_plain():
    assert apply("") == ""
    assert apply("  ,. ") == "  ,. "


def test_known_terms():
    terms = known_terms()
    assert len(terms) >= 110
    assert len(terms) == len(set(terms))
    assert terms == [c for c, _ in GLOSSARY]
    for t in terms:
        assert t and t == t.strip()
    for need in REQUIRED:
        assert need in terms, need


# Термины без вариантов: русское написание совпадает с обычным словом, поэтому
# замена не делается — термин остаётся подсказкой распознавателю.
HINT_ONLY = {"Ozon"}


def test_glossary_integrity():
    seen: dict[str, str] = {}
    for canon, variants in GLOSSARY:
        assert variants or canon in HINT_ONLY, canon
        for v in variants:
            assert v == v.lower() and "ё" not in v and v == v.strip(), v
            assert "  " not in v, v
            assert v not in seen, f"{v!r}: {canon} и {seen.get(v)}"
            seen[v] = canon


def test_every_variant_maps_to_its_term():
    for canon, variants in GLOSSARY:
        for v in variants:
            assert apply(v) == canon, (v, canon)


def test_lookup():
    assert lookup("гитхаб") == "GitHub"
    assert lookup("докером") == "Docker"
    assert lookup("гит хаб") == "GitHub"
    assert lookup("эсть") is None
    assert lookup("конфигурация") is None
    assert lookup("го") is None
    assert lookup("") is None


def test_uses_stdlib_only():
    assert glossary.apply is apply
