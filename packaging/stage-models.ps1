<#
.SYNOPSIS
  Кладёт веса в готовый пакет только для проверки (дымовой прогон).
.DESCRIPTION
  Установщик собирается без весов: они качаются при первом запуске. Но smoke.py
  запускает exe и ждёт распознавания, поэтому перед проверкой веса нужно
  положить рядом. В релизный архив они не попадают: скрипт вызывается уже после
  сборки установщика и портативного zip.
.PARAMETER Package
  Папка пакета (по умолчанию dist\dictum).
#>
[CmdletBinding()]
param(
    [string]$Package = '',
    [string]$ModelsDir = (Join-Path $env:APPDATA 'dictum\models'),
    [string]$HfHub = (Join-Path $env:USERPROFILE '.cache\huggingface\hub')
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot | Split-Path -Parent
if (-not $Package) { $Package = Join-Path $root 'dist\dictum' }
if (-not (Test-Path -LiteralPath (Join-Path $Package 'dictum.exe'))) {
    throw "Нет пакета: $Package"
}
$punctRepo = 'models--kontur-ai--sbert_punc_case_ru'
$whisperSrc = Join-Path $ModelsDir 'whisper'
$gigaSrc = Join-Path $ModelsDir 'gigaam'
$punctSrc = Join-Path $HfHub $punctRepo

function Copy-HfStore([string]$Src, [string]$Dst) {
    New-Item -ItemType Directory -Force -Path (Join-Path $Dst 'refs') | Out-Null
    $refMain = Join-Path $Src 'refs\main'
    if (Test-Path -LiteralPath $refMain) {
        Copy-Item -LiteralPath $refMain -Destination (Join-Path $Dst 'refs\main') -Force
    }
    foreach ($snap in Get-ChildItem -LiteralPath (Join-Path $Src 'snapshots') -Directory) {
        Copy-Item -LiteralPath $snap.FullName -Destination (Join-Path $Dst ('snapshots\' + $snap.Name)) -Recurse -Force
    }
}

$data = Join-Path $Package 'data'
New-Item -ItemType Directory -Force -Path (Join-Path $data 'models') | Out-Null
$whisperDst = Join-Path $data 'models\whisper'
New-Item -ItemType Directory -Force -Path $whisperDst | Out-Null
Get-ChildItem -LiteralPath $whisperSrc -File | Copy-Item -Destination $whisperDst -Force
$whisperRepo = Join-Path $whisperSrc 'models--Systran--faster-whisper-small'
if (Test-Path -LiteralPath (Join-Path $whisperRepo 'snapshots')) {
    Copy-HfStore $whisperRepo (Join-Path $whisperDst 'models--Systran--faster-whisper-small')
}
Copy-Item -LiteralPath $gigaSrc -Destination (Join-Path $data 'models\gigaam') -Recurse -Force
Copy-HfStore $punctSrc (Join-Path (Join-Path $data 'hf\hub') $punctRepo)
Write-Host 'Веса добавлены в пакет для проверки.'
