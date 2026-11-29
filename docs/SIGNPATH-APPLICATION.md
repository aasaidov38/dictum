# Заявка в SignPath Foundation: что заполнять

Черновик ответов для формы https://signpath.org (Foundation → apply). Подавать
после того, как сборка в CI отработала хотя бы один раз: SignPath смотрит на
проект целиком, и рабочая сборка из исходников — главный аргумент.

## Что понадобится

- Аккаунт SignPath (бесплатный), привязанный к GitHub-аккаунту владельца репозитория.
- Публичный репозиторий: https://github.com/aasaidov38/dictum
- Лицензия: MIT (`LICENSE`).
- Политика подписи: [docs/CODE_SIGNING.md](CODE_SIGNING.md).
- Подтверждение, что в проекте включена двухфакторная аутентификация GitHub.

## Ответы по пунктам

**Project name:** Dictum

**Project description (en):**
Dictum is a local, offline speech dictation app for Windows. It recognizes
Russian speech with GigaAM (fallback: faster-whisper), restores punctuation
with a local BERT model, and inserts the text into the active window on a
hotkey. Python + PyInstaller, one-folder build, Inno Setup installer, no
server component.

**Repository URL:** https://github.com/aasaidov38/dictum

**License:** MIT — https://github.com/aasaidov38/dictum/blob/main/LICENSE

**Code signing policy:** https://github.com/aasaidov38/dictum/blob/main/docs/CODE_SIGNING.md

**How builds are produced:** GitHub Actions, `.github/workflows/release.yml`,
windows-latest, from a tag `v*`; steps: `install.ps1` (tests), `fetch-models.ps1`
(downloads the three model weight sets), `build.ps1` (PyInstaller),
`packaging/smoke.py` (recognition check on 8 reference WAVs), Inno Setup.

**Artifacts to sign:** `dictum.exe` (PyInstaller bootloader inside the package,
produced by `build.ps1`) and `Dictum-<version>-setup.exe` (Inno Setup installer).
The portable zip is not signed; it contains the signed `dictum.exe`.

**Third-party components:** all dependencies are OSI-licensed (MIT, BSD,
Apache-2.0, LGPL-3.0). The model weights are distributed under their own
licenses and are not part of the signing target. Inventory:
https://github.com/aasaidov38/dictum/blob/main/THIRD-PARTY.md

**Commercial use:** none. The app is free; there is no paid edition, no
telemetry, no bundled third-party closed-source components.

**Binary size:** the installer is ~1.8 GB (model weights are bundled for offline
use). The signing target `dictum.exe` itself is a few megabytes.

## После одобрения

1. В настройках репозитория задать переменные `SIGNPATH_ORGANIZATION_ID`,
   `SIGNPATH_PROJECT_SLUG`, `SIGNPATH_POLICY_SLUG` и секрет `SIGNPATH_API_TOKEN`.
2. Прогнать workflow вручную и убедиться, что шаги подписи отработали, а
   `Get-AuthenticodeSignature` вернул `Valid` для exe и установщика.
3. Собрать релиз тегом `v*` и проверить, что скачанный установщик показывает
   издателя вместо «Неизвестный издатель».
