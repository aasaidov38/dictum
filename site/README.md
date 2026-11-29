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

Рядом с сайтом, в подкаталоге `download/`. Ссылки в `index.html` относительные
(`/download/Dictum-0.1.1-setup.exe`), поэтому файлы и страница живут на одном
хосте и на одном домене.

```
/opt/caddy/sites/dictum/
  index.html  style.css  img/
  download/Dictum-0.1.1-setup.exe          2,0 ГБ
  download/Dictum-0.1.1-setup.exe.sha256
  download/Dictum-0.1.1-portable.zip       1,9 ГБ
  download/Dictum-0.1.1-portable.zip.sha256
```

В контейнере Caddy этот каталог виден как `/srv/sites/dictum` — так написано
в Caddyfile. Выкладывались файлы в `/opt/caddy/sites/dictum`, то есть ровно в
тот каталог, который смонтирован в контейнер.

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
