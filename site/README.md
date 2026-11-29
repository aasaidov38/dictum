# Сайт dictum.saidov.dev

Готовая статическая страница: `index.html`, `style.css`, картинки в `img/`.
Сборка не нужна — это обычные файлы, которые отдаёт Caddy на своём сервере
`assistant` (VPS 95.81.74.236, домен `dictum.saidov.dev` смотрит туда же).

## Что где лежит

```
site/
  index.html          страница целиком
  style.css           стиль по брендбуку «Без ручной работы»
  img/dictum-256.png  иконка (из packaging/make_icon.py)
  img/settings.png    окно настроек (реальный снимок)
  img/widget-*.png    виджет в трёх состояниях (реальные снимки)
```

Скриншоты — настоящие, снятые с этой сборки:

* виджет — `.dev\shot-widget.py` (окно-подложка плюс виджет, снимок области);
* настройки — `.dev\shot-settings.py` (PrintWindow, окно рисуется в память).

## Где лежит установщик

Два места, оба публичные.

**GitHub Releases** — `aasaidov38/dictum`, тег `v0.1.1`: оба файла и
`SHA256SUMS.txt` с их хешами. Туда релиз публикует
`.github/workflows/release.yml` по тегу, руками ничего заливать не нужно. Текст
страницы релиза собирается из `packaging/release-body.md`, поэтому раздел
«Code signing policy» на ней есть у каждой версии.

Релиз там ровно один: `v0.1.0` остался тегом — ни файлов, ни описания, собранные
для него установщик и архив на GitHub не выкладывались. Поэтому страница пишет
«файлы этой версии», а не «все версии».

**Сервер** — `/opt/caddy/sites/dictum/download/`. В контейнере Caddy этот
каталог виден как `/srv/sites/dictum` — так написано в Caddyfile.
Выкладывались файлы в `/opt/caddy/sites/dictum`, то есть ровно в тот каталог,
который смонтирован в контейнер.

```
/opt/caddy/sites/dictum/
  index.html  style.css  img/
  download/Dictum-0.1.1-setup.exe          2,0 ГБ
  download/Dictum-0.1.1-setup.exe.sha256
  download/Dictum-0.1.1-portable.zip       1,9 ГБ
  download/Dictum-0.1.1-portable.zip.sha256
```

На странице кнопка ведёт на сервер, рядом ссылка «зеркало GitHub». Порядок
именно такой из-за скорости: замер из Иркутска на файлах версии 0.1.1 дал
5,4 МБ/с с сервера и 1,1 МБ/с с GitHub, причём GitHub скачет — отдельные
попытки шли на 0,5 МБ/с. Два гигабайта с сервера приходят за шесть минут, с
GitHub — от получаса до часа.

У GitHub есть жёсткий предел: **2 ГиБ на файл релиза**. `setup.exe` версии
0.1.1 занимает 1,92 ГиБ, запас — 87 МиБ. Когда модели в установщике вырастут,
файл перестанет помещаться, и его придётся либо делить на инсталлятор и
отдельный пакет моделей, либо выносить в объектное хранилище. Git LFS для
сборок не годится: на бесплатном тарифе это 2 ГБ хранилища и 2 ГБ трафика в
месяц.

## Как выложить обновление

```powershell
# страница и картинки
scp site\index.html site\style.css assistant:/opt/caddy/sites/dictum/
scp site\img\* assistant:/opt/caddy/sites/dictum/img/

# файлы для скачивания (сначала собрать: packaging\make-installer.ps1)
scp dist\Dictum-0.1.1-setup.exe dist\Dictum-0.1.1-setup.exe.sha256 assistant:/opt/caddy/sites/dictum/download/
scp dist\Dictum-0.1.1-portable.zip dist\Dictum-0.1.1-portable.zip.sha256 assistant:/opt/caddy/sites/dictum/download/
```

Сертификат Let's Encrypt Caddy выпускает и продлевает сам, отдельной настройки
не требует. Проверка после выкладки:

```powershell
curl.exe -I https://dictum.saidov.dev/download/Dictum-0.1.1-setup.exe
```

GitHub Pages не используется: страницу отдаёт Caddy на VPS `assistant`, а файлы
для скачивания лежат рядом, в `download/`. Публичное зеркало
`aasaidov38/dictum-site` и файл `CNAME` удалены — если понадобится снова, это
отдельное решение.

## Ограничения

* Шрифты Golos Text и JetBrains Mono подключаются с Google Fonts. Без интернета
  страница покажет системные — вёрстка не разъедется, но вид будет проще.
* Цифры на странице (размер, CER, скорость) взяты из замеров этой сборки.
  После новых замеров их надо обновить — источники: `README.md`,
  раздел «Что проверено», и `PACKAGING.md`, таблица квантования весов.
