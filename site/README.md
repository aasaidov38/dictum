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

**GitHub Releases** — `aasaidov38/dictum`, текущий тег `v0.3.0`: оба файла и
`SHA256SUMS.txt` с их хешами. Туда релиз публикует
`.github/workflows/release.yml` по тегу, руками ничего заливать не нужно. Текст
страницы релиза собирается из `packaging/release-body.md`, поэтому раздел
«Code signing policy» на ней есть у каждой версии.

Файлы лежат в релизах начиная с `v0.1.1`: `v0.1.0` остался тегом без файлов и
описания. Поэтому страница пишет «файлы этой версии», а не «все версии».

**Сервер** — `/opt/caddy/sites/dictum/download/`. В контейнере Caddy этот
каталог виден как `/srv/sites/dictum` — так написано в Caddyfile.
Выкладывались файлы в `/opt/caddy/sites/dictum`, то есть ровно в тот каталог,
который смонтирован в контейнер.

```
/opt/caddy/sites/dictum/
  index.html  style.css  img/
  download/Dictum-0.3.0-setup.exe          210 МБ
  download/Dictum-0.3.0-setup.exe.sha256
  download/Dictum-0.3.0-portable.zip       255 МБ
  download/Dictum-0.3.0-portable.zip.sha256
  download/SHA256SUMS.txt
```

Файлы прошлых версий после проверки новой удаляются: держать 4 ГБ старых
сборок незачем, страница ссылается только на текущую.

На странице кнопка ведёт на сервер, рядом ссылка «зеркало GitHub». Порядок
именно такой из-за скорости: замер из Иркутска на файлах версии 0.1.1 дал
5,4 МБ/с с сервера и 1,1 МБ/с с GitHub, причём GitHub скачет — отдельные
попытки шли на 0,5 МБ/с. Два гигабайта с сервера приходят за шесть минут, с
GitHub — от получаса до часа.

У GitHub есть жёсткий предел: **2 ГиБ на файл релиза**. Установщик 0.3.0 весит
210 МБ, архив весов — 1,68 ГиБ (1 809 066 535 байт): оба помещаются с запасом.
Веса лежат на нашем сервере в `/opt/caddy/sites/dictum/models/v1/` и дублируются
GitHub-релизом `models-v1`; приложение берёт их оттуда при первом запуске.
Git LFS для сборок не годится: на бесплатном тарифе это 2 ГБ хранилища и 2 ГБ
трафика в месяц.

## Как выложить обновление

Страница и картинки:

```powershell
scp site\index.html site\style.css assistant:/opt/caddy/sites/dictum/
scp site\img\* assistant:/opt/caddy/sites/dictum/img/
```

Файлы для скачивания сервер забирает сам из релиза — гнать 4 ГБ из Иркутска
через `scp` незачем, у сервера канал датацентра:

```bash
ssh assistant
cd /opt/caddy/sites/dictum/download
base=https://github.com/aasaidov38/dictum/releases/download/v0.3.0
curl -fsSL -O $base/SHA256SUMS.txt
curl -fL --retry 5 --retry-all-errors -O $base/Dictum-0.3.0-setup.exe
curl -fL --retry 5 --retry-all-errors -O $base/Dictum-0.3.0-portable.zip
sha256sum -c SHA256SUMS.txt          # обе строки должны быть OK
```

Суммы для ссылок «sha256» берутся из того же `SHA256SUMS.txt`: в файле релиза
строка `хеш  имя`, страница ожидает ровно такую же в
`Dictum-0.3.0-setup.exe.sha256` и `Dictum-0.3.0-portable.zip.sha256`.

Сертификат Let's Encrypt Caddy выпускает и продлевает сам, отдельной настройки
не требует. Проверка после выкладки:

```powershell
curl.exe -I https://dictum.saidov.dev/download/Dictum-0.3.0-setup.exe
curl.exe -I https://dictum.saidov.dev/download/Dictum-0.3.0-portable.zip.sha256
```

Размер в ответе (`content-length`) должен совпадать с размером файла в релизе.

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
