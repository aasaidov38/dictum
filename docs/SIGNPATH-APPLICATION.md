# Заявка в SignPath Foundation: готовые значения полей

Форма: <https://signpath.org/apply>. Логин не нужен, это публичная форма HubSpot
внутри iframe; отправка требует пройти reCAPTCHA. Ниже — значения, которые
вписываются один в один. Обязательные поля помечены `*`.

## Поля

| поле | значение |
| --- | --- |
| Project Name`*` | `Dictum` |
| Repository URL`*` | `https://github.com/aasaidov38/dictum` |
| Homepage URL`*` | `https://dictum.saidov.dev` |
| Download URL | `https://dictum.saidov.dev/#install` |
| Privacy Policy URL | `https://dictum.saidov.dev/#privacy` |
| Wikipedia URL | — (оставить пустым) |
| Tagline`*` | `Offline Russian speech dictation for Windows: speech is recognized on the user's own computer and pasted into any window.` |
| Category`*` | `Productivity` |
| Description`*` | см. ниже |
| Reputation`*` | см. ниже |
| Maintainer Type | `Individual maintainer(s)` |
| Build System`*` | `GitHub Actions` |
| First Name`*` | `Aleksandr` |
| Last Name`*` | `Saidov` |
| Email`*` | `me@saidov.dev` |
| Company Name | — (оставить пустым) |
| Primary Discovery Channel`*` | `Organic search` |
| Please specify the exact source | `Web search for free code signing for open source projects, found signpath.org` |

Галочки: согласие с Code of Conduct (`*`) и согласие на обработку данных (`*`).
Вторую, «I agree to receive other communications», не ставим.

## Description

> Dictum is a local dictation app for Windows 10 and 11. The user holds the right
> Ctrl key, speaks Russian, and receives ready text — with commas, capital letters
> and filler words removed — pasted into the window that had focus. Speech is
> recognized by GigaAM (fallback: faster-whisper) and punctuation is restored by
> a local BERT model, both running on the CPU, offline. The program does not send
> audio anywhere. It is written in Python, packaged with PyInstaller as a
> one-folder application, and shipped as an Inno Setup installer; there is no
> server component, no telemetry and no paid edition. MIT licensed.

## Reputation

Честный текст на текущий момент (проект выпущен в ноябре 2026, публичных
метрик ещё нет):

> Dictum was released in November 2026, so there is no press coverage or download
> history to link yet. What can be verified today: the project is MIT licensed,
> every release is built from source in public on GitHub Actions, and the build is
> gated by 241 automated tests plus a recognition check on eight reference
> recordings — the workflow run is public in the repository's Actions tab. The
> maintainer, Aleksandr Saidov, publishes about automation and hands-on tooling
> (https://saidov.dev, https://t.me/bez_ruchnoy_raboty) and is the only author of
> the code base, which is small enough to be reviewed end to end.

## Статус заявки

Отправлена 29 ноября 2026 года. Ответа пока нет.

SignPath в разделе «Common misunderstandings» пишет прямо: сертификат выдают на
имя SignPath Foundation, поэтому для исполняемых программ нужна проверяемая
репутация — «we cannot sign binaries based on source code that nobody knows».
Репозиторий открыт 28 ноября 2026, звёзд, скачиваний и внешних упоминаний нет,
поэтому отказ вероятен: на момент отправки проекту был один день.

Если отказ придёт, повторная заявка подаётся, когда появятся следы использования:
скачивания на сайте, звёзды или обсуждение в репозитории, публикация о программе
в своём канале. Спорить с отказом бессмысленно — в тех же «Common
misunderstandings» прямо просят не аргументировать политику. Правится только блок
Reputation, всё остальное в таблице выше остаётся как есть.

Если пришлют вопросы (а не отказ) — отвечать быстро и по существу: ручное ревью
идёт по переписке, и задержка ответа работает против проекта.

## После одобрения

1. В настройках репозитория задать переменные `SIGNPATH_ORGANIZATION_ID`,
   `SIGNPATH_PROJECT_SLUG`, `SIGNPATH_POLICY_SLUG` и секрет `SIGNPATH_API_TOKEN`.
2. Прогнать workflow вручную и убедиться, что шаги подписи отработали, а
   `Get-AuthenticodeSignature` вернул `Valid` для exe и установщика.
3. Собрать релиз тегом `v*` и проверить, что скачанный установщик показывает
   издателя SignPath Foundation вместо «Неизвестный издатель».
4. Переписать в [site/index.html](../site/index.html) и
   [CODE_SIGNING.md](CODE_SIGNING.md) фразу о том, что сборки не подписаны, на
   «подпись включена», иначе страница будет врать о статусе.

## Что уже сделано под требования SignPath

| требование | где |
| --- | --- |
| OSI-лицензия без двойного лицензирования | [LICENSE](../LICENSE), MIT |
| Сборка из исходников, проверяемая | `.github/workflows/release.yml`, тег `v*` |
| Выпущенная версия в том виде, который подписываем | релиз `v0.2.2`, тег и GitHub Release; файлы есть и у `v0.1.1` |
| Политика подписи на главной и на странице загрузки | раздел «Code signing policy» на https://dictum.saidov.dev |
| Политика подписи в тексте релиза | страницы релизов `v0.2.2` и `v0.1.1`, шаблон [packaging/release-body.md](../packaging/release-body.md), шаг «Тело релиза» в CI |
| Фраза «Free code signing provided by SignPath.io, certificate by SignPath Foundation» | [site/index.html](../site/index.html), [CODE_SIGNING.md](CODE_SIGNING.md) |
| Роли: коммиты, ревью, одобрение подписи | [CODE_SIGNING.md](CODE_SIGNING.md), раздел «Роли в проекте» |
| Политика приватности | https://dictum.saidov.dev/#privacy |
| Метаданные ProductName/ProductVersion в подписываемых файлах | `packaging/version_info.txt`, `packaging/installer.iss`; согласованность проверяет `tests/test_version_metadata.py` |
| Ручное одобрение каждого релиза | approver — @aasaidov38, тег ставится вручную |
