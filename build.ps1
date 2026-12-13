<#
.SYNOPSIS
  Собирает переносимый пакет Dictum (PyInstaller, one-folder) в <OutDir>\dictum.
.DESCRIPTION
  Одна сборка: GigaAM, запасной faster-whisper и локальная модель пунктуации.
  Лёгкого варианта больше нет: он расходился с основным по качеству текста,
  а выигрыш в размере давал только на узком канале. Размер уменьшается иначе —
  уборкой ненужного в packaging\prune.py и квантованием весов.
.PARAMETER NoZip
  Не упаковывать результат в zip.
.PARAMETER NoPrune
  Не убирать из пакета заголовки torch, .lib, onnxruntime и т. п.
.PARAMETER Quantized
  Брать whisper из %APPDATA%\dictum\models-quantized (сжатый int8, готовит
  packaging\quantize.py). Вес файла вдвое меньше, распознавание то же.
.PARAMETER OutDir
  Куда класть сборку (по умолчанию dist рядом со скриптом).
.PARAMETER ModelsDir
  Откуда брать веса STT (по умолчанию %APPDATA%\dictum\models).
.PARAMETER HfHub
  Кэш Hugging Face с моделью пунктуации (по умолчанию %USERPROFILE%\.cache\huggingface\hub).
#>
[CmdletBinding()]
param(
    [switch]$NoZip,
    [switch]$WithModels,
    [switch]$NoPrune,
    [switch]$Quantized,
    [string]$OutDir = '',
    [string]$ModelsDir = (Join-Path $env:APPDATA 'dictum\models'),
    [string]$HfHub = (Join-Path $env:USERPROFILE '.cache\huggingface\hub')
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$py = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $py)) { throw 'Нет .venv: сначала запустите install.ps1' }
if (-not [IO.Path]::IsPathRooted($OutDir) -and $OutDir) { $OutDir = Join-Path $root $OutDir }
if (-not $OutDir) { $OutDir = Join-Path $root 'dist' }
$punctRepo = 'models--kontur-ai--sbert_punc_case_ru'

function Get-DirMB([string]$Path) {
    $sum = (Get-ChildItem -LiteralPath $Path -Recurse -File -Force | Measure-Object Length -Sum).Sum
    return [math]::Round($sum / 1MB, 0)
}
function Invoke-Checked([string]$Exe, [string[]]$Arguments, [string]$Step) {
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "${Step}: ошибка (код $LASTEXITCODE)" }
}

function Copy-HfStore([string]$Src, [string]$Dst) {
    # Копия кэша Hugging Face без blobs: snapshots и refs, файлы разыменованы.
    #
    # В blobs лежат те же файлы вторым экземпляром. На машине разработчика это
    # жёсткие ссылки и лишнего места они не занимают, а на чистой машине — обычные
    # копии, и пакет раздувается почти вдвое (в CI: 4,2 ГБ вместо 2,2 ГБ).
    # Приложение читает веса из snapshots, поэтому blobs в пакете не нужны.
    New-Item -ItemType Directory -Force -Path (Join-Path $Dst 'refs') | Out-Null
    $refMain = Join-Path $Src 'refs\main'
    if (Test-Path -LiteralPath $refMain) {
        Copy-Item -LiteralPath $refMain -Destination (Join-Path $Dst 'refs\main') -Force
    }
    $snaps = Join-Path $Src 'snapshots'
    if (-not (Test-Path -LiteralPath $snaps)) { throw "В кэше нет snapshots: $Src" }
    foreach ($snap in Get-ChildItem -LiteralPath $snaps -Directory) {
        # Copy-Item разыменовывает ссылки и кладёт настоящие файлы — один раз.
        Copy-Item -LiteralPath $snap.FullName -Destination (Join-Path $Dst ('snapshots\' + $snap.Name)) -Recurse -Force
    }
}

$version = (Select-String -LiteralPath (Join-Path $root 'dictum\__init__.py') -Pattern '__version__\s*=\s*"([^"]+)"').Matches[0].Groups[1].Value
Write-Host "Dictum $version, каталог сборки: $OutDir"

# Веса по умолчанию в сборку не входят: они качаются при первом запуске.
# -WithModels собирает полный пакет для офлайн-проверки и офлайн-архива.
$gigaSrc = Join-Path $ModelsDir 'gigaam'
$whisperSrc = if ($Quantized) { Join-Path $env:APPDATA 'dictum\models-quantized\whisper' }
              else { Join-Path $ModelsDir 'whisper' }
$punctSrc = Join-Path $HfHub $punctRepo
if ($WithModels) {
    if (-not (Test-Path -LiteralPath $whisperSrc)) {
        if ($Quantized) { throw "Нет сжатого whisper: $whisperSrc (см. packaging\quantize.py)" }
        throw "Нет весов whisper: $whisperSrc"
    }
    if (-not (Test-Path -LiteralPath $gigaSrc)) { throw "Нет весов GigaAM: $gigaSrc" }
    if (-not (Test-Path -LiteralPath $punctSrc)) { throw "Нет кэша пунктуации: $punctSrc" }
    Write-Host ("whisper: {0}{1}" -f $whisperSrc, $(if ($Quantized) { ' (int8)' } else { '' }))
} else {
    Write-Host 'Сборка без весов: установщик тонкий, модели скачиваются при первом запуске.'
}

# 1. PyInstaller
$pkg = Join-Path $OutDir 'dictum'
$work = Join-Path $root '.dev\build\work'
if (Test-Path -LiteralPath $pkg) { Remove-Item -LiteralPath $pkg -Recurse -Force }
Push-Location -LiteralPath $root
try {
    Invoke-Checked $py @('-m', 'PyInstaller', 'dictum.spec', '--noconfirm', '--clean',
        '--distpath', $OutDir, '--workpath', $work) 'PyInstaller'
} finally {
    Pop-Location
}
if (-not (Test-Path -LiteralPath (Join-Path $pkg 'dictum.exe'))) { throw 'dictum.exe не создан' }

# 1б. Уборка: заголовки torch, .lib, protoc, onnxruntime, лишние семейства
# transformers. Работать без них можно (это проверяет packaging\smoke.py),
# но место они занимают заметное. -NoPrune оставляет пакет как есть —
# пригодится, если понадобится отладить саму сборку.
if (-not $NoPrune) {
    $before = Get-DirMB $pkg
    $quarantine = Join-Path $root '.dev\prune-quarantine'
    # Карантин прошлой сборки к новой не относится: пакет только что собран заново.
    if (Test-Path -LiteralPath $quarantine) { Remove-Item -LiteralPath $quarantine -Recurse -Force }
    Write-Host 'Убираю из пакета то, что нужно только компоновщику...'
    Invoke-Checked $py @((Join-Path $root 'packaging\prune.py'), '--package', $pkg,
        '--quarantine', $quarantine) 'Уборка пакета'
    $after = Get-DirMB $pkg
    Write-Host ("Пакет после уборки: {0} МБ (было {1} МБ, освободилось {2} МБ)" -f $after, $before, ($before - $after))
}

# 2. Данные: модели, кэш, стартовый конфиг
$data = Join-Path $pkg 'data'
New-Item -ItemType Directory -Force -Path (Join-Path $data 'models') | Out-Null
if ($WithModels) {
    Write-Host 'Копирую веса whisper...'
    $whisperDst = Join-Path $data 'models\whisper'
    New-Item -ItemType Directory -Force -Path $whisperDst | Out-Null
    # В источнике бывает и плоская выкладка (config.json и model.bin рядом), и кэш
    # Hugging Face. Копируем и то и другое, но кэш — без blobs.
    Get-ChildItem -LiteralPath $whisperSrc -File | Copy-Item -Destination $whisperDst -Force
    $whisperRepo = Join-Path $whisperSrc 'models--Systran--faster-whisper-small'
    if (Test-Path -LiteralPath (Join-Path $whisperRepo 'snapshots')) {
        Copy-HfStore $whisperRepo (Join-Path $whisperDst 'models--Systran--faster-whisper-small')
    } elseif (-not (Test-Path -LiteralPath (Join-Path $whisperDst 'model.bin'))) {
        throw "В весах whisper нет ни model.bin, ни кэша Hugging Face: $whisperSrc"
    }
    Write-Host 'Копирую веса GigaAM...'
    Copy-Item -LiteralPath $gigaSrc -Destination (Join-Path $data 'models\gigaam') -Recurse -Force
    Write-Host 'Копирую кэш пунктуации...'
    Copy-HfStore $punctSrc (Join-Path (Join-Path $data 'hf\hub') $punctRepo)
} else {
    Write-Host 'Веса не копирую: их скачает приложение при первом запуске.'
}

$cfg = [ordered]@{
    version   = 1
    providers = @()
    keys      = [ordered]@{}
    stt       = [ordered]@{ offline_only = $true; engine = 'auto' }
    cleanup   = [ordered]@{ punctuate = 'auto' }
    ui        = [ordered]@{ tray = $true; overlay = $true }
}
$json = $cfg | ConvertTo-Json -Depth 6
[IO.File]::WriteAllText((Join-Path $data 'config.json'), $json, (New-Object Text.UTF8Encoding($false)))

# 3. Памятка по-русски (UTF-8 с BOM, чтобы Блокнот не ломал кириллицу)
$readmeName = 'README-' + [string]::Join('', [char[]](0x043F,0x0435,0x0440,0x0435,0x043D,0x043E,0x0441)) + '.txt'
$readmeSrc = Join-Path $root 'packaging\README-perenos.txt'
if (-not (Test-Path -LiteralPath $readmeSrc)) { throw "Нет шаблона памятки: $readmeSrc" }
$text = [IO.File]::ReadAllText($readmeSrc, [Text.Encoding]::UTF8).Replace('{VERSION}', $version)
[IO.File]::WriteAllText((Join-Path $pkg $readmeName), $text, (New-Object Text.UTF8Encoding($true)))

# 3б. Лицензии: MIT на код и тексты сторонних лицензий (LGPL у pynput и pystray).
# Без них установщик раздаёт LGPL-компоненты без положенного уведомления.
$licSrc = Join-Path $root 'packaging\licenses'
if (-not (Test-Path -LiteralPath $licSrc)) { throw "Нет папки лицензий: $licSrc" }
$licDst = Join-Path $pkg 'licenses'
if (Test-Path -LiteralPath $licDst) { Remove-Item -LiteralPath $licDst -Recurse -Force }
Copy-Item -LiteralPath $licSrc -Destination $licDst -Recurse -Force
Copy-Item -LiteralPath (Join-Path $root 'LICENSE') -Destination (Join-Path $licDst 'LICENSE-Dictum.txt') -Force
Copy-Item -LiteralPath (Join-Path $root 'THIRD-PARTY.md') -Destination (Join-Path $licDst 'THIRD-PARTY.md') -Force

# 4. Итог
Write-Host ("Папка пакета: {0} ({1} МБ)" -f $pkg, (Get-DirMB $pkg))
if (-not $NoZip) {
    $zip = Join-Path $OutDir "dictum-$version.zip"
    if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip -Force }
    Write-Host 'Упаковываю zip...'
    Compress-Archive -LiteralPath $pkg -DestinationPath $zip -CompressionLevel Optimal
    Write-Host ("Zip: {0} ({1} МБ)" -f $zip, [math]::Round((Get-Item -LiteralPath $zip).Length / 1MB, 0))
}
