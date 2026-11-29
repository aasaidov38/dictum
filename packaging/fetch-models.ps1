<#
.SYNOPSIS
  Скачивает веса моделей, которые build.ps1 копирует в пакет.
.DESCRIPTION
  Нужен на чистой машине и в CI: там нет ни весов GigaAM, ни faster-whisper,
  ни кэша пунктуации, а build.ps1 ничего не скачивает — он только копирует.

  Работает через сами движки приложения (packaging\fetch_models.py), поэтому
  раскладка получается ровно та, которую приложение читает при запуске.
  Уже скачанное не перекачивается: каждый шаг проверяет свой признак.

  Каталоги по умолчанию совпадают с параметрами build.ps1: -ModelsDir и -HfHub.
.PARAMETER ModelsDir
  Куда класть веса STT (по умолчанию %APPDATA%\dictum\models).
.PARAMETER HfHub
  Кэш Hugging Face для модели пунктуации (по умолчанию %USERPROFILE%\.cache\huggingface\hub).
.PARAMETER SkipWhisper
  Не скачивать faster-whisper.
.PARAMETER SkipGigaAM
  Не скачивать GigaAM.
.PARAMETER SkipPunctuation
  Не скачивать модель пунктуации.
#>
[CmdletBinding()]
param(
    [string]$ModelsDir = (Join-Path $env:APPDATA 'dictum\models'),
    [string]$HfHub = (Join-Path $env:USERPROFILE '.cache\huggingface\hub'),
    [switch]$SkipWhisper,
    [switch]$SkipGigaAM,
    [switch]$SkipPunctuation
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot | Split-Path -Parent
$py = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $py)) { throw 'Нет .venv: сначала запустите install.ps1' }

$cliArgs = @((Join-Path $root 'packaging\fetch_models.py'), '--models-dir', $ModelsDir, '--hf-hub', $HfHub)
if ($SkipWhisper) { $cliArgs += '--skip-whisper' }
if ($SkipGigaAM) { $cliArgs += '--skip-gigaam' }
if ($SkipPunctuation) { $cliArgs += '--skip-punctuation' }

& $py @cliArgs
if ($LASTEXITCODE -ne 0) { throw "Загрузка весов: ошибка (код $LASTEXITCODE)" }
