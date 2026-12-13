"""Собирает полный справочник из dictum/cleanup/glossary.py.

Пишет два файла: docs/GLOSSARY.md для репозитория и site/glossary.html для
сайта. Запускать после правки глоссария:

    .\\.venv\\Scripts\\python.exe tools\\make_glossary.py
"""
from __future__ import annotations

import html
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dictum.cleanup.glossary import GLOSSARY  # noqa: E402

HINT_NOTE = (
    "«—» значит, что название только подсказывает распознавателю правильное "
    "написание, а замены нет: по-русски оно совпадает с обычным словом "
    "(«кодекс», «курсор», «блендер», «сигнал»)."
)


def rows() -> list[tuple[str, str]]:
    return [(canon, ", ".join(variants)) for canon, variants in GLOSSARY]


def write_markdown(path: Path) -> None:
    items = rows()
    lines = [
        "# Словарь Dictum",
        "",
        f"Полный встроенный справочник: **{len(items)} названий**. Здесь то, что",
        "приложение узнаёт в русской диктовке и пишет канонически.",
        "",
        HINT_NOTE,
        "",
        "| написание | как слышится |",
        "| --- | --- |",
    ]
    for canon, variants in items:
        lines.append(f"| {canon} | {variants or '—'} |")
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def write_site(path: Path) -> None:
    items = rows()
    body = "\n".join(
        f"        <tr><td>{html.escape(canon)}</td><td>{html.escape(variants or '—')}</td></tr>"
        for canon, variants in items
    )
    page = f"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Словарь терминов — Dictum</title>
<meta name="description" content="Полный встроенный словарь Dictum: {len(items)} названий — сервисы, сайты, аббревиатуры, бренды, инструменты разработки и нейросети.">
<meta property="og:title" content="Словарь терминов — Dictum">
<meta property="og:description" content="{len(items)} названий: от GitHub и Docker до Claude Code и Кинопоиска.">
<meta property="og:type" content="website">
<meta property="og:url" content="https://dictum.saidov.dev/glossary.html">
<meta property="og:image" content="https://dictum.saidov.dev/img/dictum-256.png">
<link rel="icon" href="img/dictum-256.png" type="image/png">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Golos+Text:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap" rel="stylesheet">
<link rel="stylesheet" href="style.css?v=3">
</head>
<body>

<header class="top">
  <div class="wrap">
    <a class="brand" href="./"><img src="img/dictum-256.png" alt="" width="28" height="28"><span>Dictum</span></a>
    <nav class="top">
      <a href="index.html#how">Как работает</a>
      <a href="index.html#install">Установка</a>
      <a href="index.html#faq">Вопросы</a>
      <a href="glossary.html">Словарь</a>
      <a href="changelog.html">Изменения</a>
      <a href="roadmap.html">План</a>
    </nav>
  </div>
</header>

<main>
  <section class="first">
    <div class="wrap">
      <p class="mono">[ словарь ]</p>
      <h1>{len(items)} названий, которые Dictum пишет правильно</h1>
      <p class="lead">Распознаватель слышит «гитхаб», «кубернетес» и «дипсик» и пишет их кириллицей. Dictum возвращает каноническое написание по этому списку — без сети и без модели.</p>
      <p>{html.escape(HINT_NOTE)}</p>
      <table>
        <thead>
          <tr><th>написание</th><th>как слышится</th></tr>
        </thead>
        <tbody>
{body}
        </tbody>
      </table>
      <p class="mono" style="margin-top: 24px;">Своё название можно добавить в настройках: <span class="num">dictum.exe fix &lt;как слышали&gt; &lt;как писать&gt;</span></p>
    </div>
  </section>
</main>

<footer>
  <div class="wrap">
    <div class="row">
      <div>
        <span class="mono">[ dictum · диктовка ]</span>
        <span>Александр Саидов, 2026</span>
      </div>
      <div>
        <a href="index.html">Главная</a> ·
        <a href="changelog.html">История версий</a> ·
        <a href="roadmap.html">План развития</a> ·
        <a href="https://github.com/aasaidov38/dictum">github</a> ·
        <a href="https://t.me/bez_ruchnoy_raboty">@bez_ruchnoy_raboty</a>
      </div>
    </div>
  </div>
</footer>

</body>
</html>
"""
    path.write_text(page, encoding="utf-8")


def main() -> int:
    write_markdown(ROOT / "docs" / "GLOSSARY.md")
    write_site(ROOT / "site" / "glossary.html")
    print(f"готово: {len(GLOSSARY)} названий")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
