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
    "Wildberries Ozon Avito VK Habr Reddit Twitter Facebook Instagram TikTok LinkedIn Spotify OBS "
    "Яндекс Кинопоиск Иви Окко RuTube Сбер Тинькофф ВТБ ЮMoney AliExpress Alibaba Amazon eBay Etsy "
    "Booking Uber Netflix Twitch Vimeo SoundCloud Deezer Shazam Substack Patreon Boosty Viber "
    "WeChat Signal Threads Mastodon Bluesky Википедия Dropbox iCloud Obsidian Evernote Airtable "
    "ClickUp Todoist Jitsi PayPal Stripe Wise Revolut Binance Coinbase Bybit MetaMask "
    "PlayStation Xbox Nintendo Ubisoft Rockstar JetBrains WebStorm Rider CLion GoLand DataGrip "
    "Swagger OpenAPI gRPC WebSocket WebRTC JWT OAuth SSO SAML LDAP Kerberos VPN SSH FTP SMTP "
    "DNS DHCP TCP UDP IP TLS SSL CDN DDoS XSS CSRF CAPTCHA CPU GPU SSD HDD NVMe USB HDMI BIOS "
    "UEFI LLM NLP OCR RAG MVP SLA KPI CRM ERP SEO SaaS B2B B2C Podman Helm Istio Envoy HAProxy "
    "Tomcat MinIO Maven Gradle CMake Bazel Yarn Vite Webpack ESLint Prettier Jest Cypress "
    "Playwright Selenium Pytest Spring Hibernate Blazor Tauri Svelte Nuxt PHP Haskell Dart Lua "
    "MATLAB Solidity Fortran COBOL Perl Apple MacBook Samsung Xiaomi Huawei Honor Sony LG Intel "
    "AMD NVIDIA Qualcomm ASUS Acer Lenovo Dell Logitech Razer Kingston Seagate MikroTik "
    "Microsoft Adobe Autodesk Unity Salesforce IBM Oracle Siemens Philips Xerox Tesla SpaceX Meta "
    "Photoshop InDesign Lightroom AutoCAD GIMP Inkscape Audacity SketchUp Blender Sketch Canva "
    "Gemini Copilot Midjourney Llama Mistral Perplexity Grok Whisper LangChain Ollama GigaAM "
    "Codex Cursor Windsurf Cline Aider Continue Tabnine Replit Zed Neovim Vim Emacs Linear "
    "Qwen Kimi GLM OpenRouter Phind Runway ElevenLabs Suno Udio DALL-E"
).split() + ["VS Code", "Visual Studio", "IntelliJ IDEA", "Sublime Text", "Google Cloud",
             "Hugging Face", "Node.js", "Inno Setup", "Stack Overflow", "Yandex Cloud",
             "VK Видео", "VK Музыка", "Google Docs", "Google Sheets", "Google Drive",
             "Google Meet", "OneDrive", "Apple Music", "Stable Diffusion", "After Effects",
             "Adobe Illustrator", "Premiere Pro", "Active Directory", "Argo CD", "Spring Boot",
             "Epic Games", "Battle.net", "TP-Link", "Unreal Engine", "DaVinci Resolve",
             "Docker Compose", "CI/CD", ".NET", "ASP.NET", "Next.js", "Claude Code",
             "GitHub Copilot", "LM Studio", "NotebookLM", "HuggingChat", "Amazon Q",
             "Docker Desktop"]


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
    # соседи новых терминов: обычные слова не должны стать брендами
    "на берегу Амазонки шумит лес",
    "в зоопарке старый мастодонт",
    "над морем дует мистраль",
    "в зоопарке живёт лама",
    "мои одноклассники придут в гости",
    "купил обсидиан и блендер для смузи",
    "сигнал пропал и старт отменили",
    "в магазине есть киви и юла",
    "иллюстратор нарисовал премьера",
    "офис и скетч остались в папке",
    "виза и канва лежат на столе",
    "медиум сказал, что всё хорошо",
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


@pytest.mark.parametrize("src, expected", [
    ("открой яндекс", "открой Яндекс"),
    ("зайди в нетфликс", "зайди в Netflix"),
    ("скинь в дропбокс", "скинь в Dropbox"),
    ("настрой впн", "настрой VPN"),
    ("проверь днс", "проверь DNS"),
    ("залей в гугл докс", "залей в Google Docs"),
    ("купи на алиэкспресс", "купи на AliExpress"),
    ("сохрани в айклауд", "сохрани в iCloud"),
    ("оплати через пейпал", "оплати через PayPal"),
    ("собери через мавен", "собери через Maven"),
    ("обнови градл", "обнови Gradle"),
    ("подними спринг бут", "подними Spring Boot"),
    ("включи иксбокс", "включи Xbox"),
    ("в телеге про тредс", "в телеге про Threads"),
])
def test_services_and_abbreviations(src, expected):
    assert apply(src) == expected


@pytest.mark.parametrize("text", [
    "амазонка, мастодонт, мистраль, лама",
    "обсидиан, блендер, сигнал, одноклассники",
    "киви, юла, виза, канва, премьер, офис",
])
def test_brand_lookalike_words_intact(text):
    assert apply(text) == text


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
    assert len(terms) >= 350
    assert len(terms) == len(set(terms))
    assert terms == [c for c, _ in GLOSSARY]
    for t in terms:
        assert t and t == t.strip()
    for need in REQUIRED:
        assert need in terms, need


# Термины без вариантов: русское написание совпадает с обычным словом, поэтому
# замена не делается — термин остаётся подсказкой распознавателю.
HINT_ONLY = {"Ozon", "Odnoklassniki", "Дзен", "Signal", "Blender", "Sketch", "Canva",
             "Meta", "QIWI", "Obsidian", "Codex", "Cursor", "Windsurf", "DALL-E"}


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
