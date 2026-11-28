<#
.SYNOPSIS
  Собирает переносимый пакет Dictum (PyInstaller, one-folder) в <OutDir>\dictum.
.PARAMETER Lite
  Без torch/GigaAM/пунктуации: только faster-whisper, тексты идут через правила.
.PARAMETER NoZip
  Не упаковывать результат в zip.
.PARAMETER NoPrune
  Не убирать из пакета заголовки torch, .lib, onnxruntime и т. п.
.PARAMETER OutDir
  Куда класть сборку (по умолчанию dist рядом со скриптом).
.PARAMETER ModelsDir
  Откуда брать веса STT (по умолчанию %APPDATA%\dictum\models).
.PARAMETER HfHub
  Кэш Hugging Face с моделью пунктуации (по умолчанию %USERPROFILE%\.cache\huggingface\hub).
#>
[CmdletBinding()]
param(
    [switch]$Lite,
    [switch]$NoZip,
    [switch]$NoPrune,
    [string]$OutDir = '',
    [string]$ModelsDir = (Join-Path $env:APPDATA 'dictum\models'),
    [string]$HfHub = (Join-Path $env:USERPROFILE '.cache\huggingface\hub')
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$py = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $py)) { throw 'Нет .venv: сначала запустите install.ps1' }
if (-not [IO.Path]::IsPathRooted($OutDir) -and $OutDir) { $OutDir = Join-Path $root $OutDir }
$punctRepo = 'models--kontur-ai--sbert_punc_case_ru'

function Get-DirMB([string]$Path) {
    $sum = (Get-ChildItem -LiteralPath $Path -Recurse -File -Force | Measure-Object Length -Sum).Sum
    return [math]::Round($sum / 1MB, 0)
}
function Invoke-Checked([string]$Exe, [string[]]$Arguments, [string]$Step) {
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "${Step}: ошибка (код $LASTEXITCODE)" }
}

$version = (Select-String -LiteralPath (Join-Path $root 'dictum\__init__.py') -Pattern '__version__\s*=\s*"([^"]+)"').Matches[0].Groups[1].Value
$mode = if ($Lite) { 'lite' } else { 'full' }
$modeTitle = if ($Lite) { 'лёгкая' } else { 'полная' }
# Абзац-пояснение для памятки: чем эта сборка отличается от другой.
$modeNote = if ($Lite) {
    @'
Это ЛЁГКАЯ сборка: внутри только faster-whisper small, без GigaAM и без
модели пунктуации. Знаки препинания и заглавные буквы берутся из самой
расшифровки, а перечисления и тире поправляет набор правил; в остальном
текст грубее, чем в полной сборке. Зато папка в 3,5 раза меньше и
программа готова к диктовке примерно через секунду после запуска.
'@
} else {
    @'
В комплекте два движка распознавания: GigaAM и запасной faster-whisper,
а также локальная модель пунктуации — она расставляет знаки, заглавные
буквы и цифры. Первый запуск прогревает модели 15–20 секунд.
'@
}
$modeNote = $modeNote.Trim()
# Разные каталоги по умолчанию: иначе полная и лёгкая сборки затирают друг друга.
if (-not $OutDir) { $OutDir = Join-Path $root $(if ($Lite) { 'dist-lite' } else { 'dist' }) }
Write-Host "Dictum $version, сборка: $mode, каталог: $OutDir"

# Проверим источники моделей до долгой сборки.
$gigaSrc = Join-Path $ModelsDir 'gigaam'
$whisperSrc = Join-Path $ModelsDir 'whisper'
$punctSrc = Join-Path $HfHub $punctRepo
if (-not (Test-Path -LiteralPath $whisperSrc)) { throw "Нет весов whisper: $whisperSrc" }
if (-not $Lite) {
    if (-not (Test-Path -LiteralPath $gigaSrc)) { throw "Нет весов GigaAM: $gigaSrc" }
    if (-not (Test-Path -LiteralPath $punctSrc)) { throw "Нет кэша пунктуации: $punctSrc" }
}

# 1. PyInstaller
$pkg = Join-Path $OutDir 'dictum'
$work = Join-Path $root '.dev\build\work'
if (Test-Path -LiteralPath $pkg) { Remove-Item -LiteralPath $pkg -Recurse -Force }
$env:DICTUM_LITE = if ($Lite) { '1' } else { '0' }
Push-Location -LiteralPath $root
try {
    Invoke-Checked $py @('-m', 'PyInstaller', 'dictum.spec', '--noconfirm', '--clean',
        '--distpath', $OutDir, '--workpath', $work) 'PyInstaller'
} finally {
    Remove-Item Env:\DICTUM_LITE -ErrorAction SilentlyContinue
    Pop-Location
}
if (-not (Test-Path -LiteralPath (Join-Path $pkg 'dictum.exe'))) { throw 'dictum.exe не создан' }

# 1б. Уборка: заголовки torch, .lib, protoc, onnxruntime, лишние семейства
# transformers. Работать без них можно (это проверяет packaging\smoke.py),
# но место они занимают заметное. -NoPrune оставляет пакет как есть —
# пригодится, если понадобится отладить саму сборку.
if (-not $NoPrune) {
    $before = Get-DirMB $pkg
    Write-Host 'Убираю из пакета то, что нужно только компоновщику...'
    Invoke-Checked $py @((Join-Path $root 'packaging\prune.py'), '--package', $pkg,
        '--quarantine', (Join-Path $root ".dev\prune-quarantine-$mode")) 'Уборка пакета'
    $after = Get-DirMB $pkg
    Write-Host ("Пакет после уборки: {0} МБ (было {1} МБ, освободилось {2} МБ)" -f $after, $before, ($before - $after))
}

# 2. Данные: модели, кэш, стартовый конфиг
$data = Join-Path $pkg 'data'
New-Item -ItemType Directory -Force -Path (Join-Path $data 'models') | Out-Null
Write-Host 'Копирую веса whisper...'
Copy-Item -LiteralPath $whisperSrc -Destination (Join-Path $data 'models\whisper') -Recurse -Force
if (-not $Lite) {
    Write-Host 'Копирую веса GigaAM...'
    Copy-Item -LiteralPath $gigaSrc -Destination (Join-Path $data 'models\gigaam') -Recurse -Force
    Write-Host 'Копирую кэш пунктуации...'
    $hubDst = Join-Path $data 'hf\hub'
    New-Item -ItemType Directory -Force -Path $hubDst | Out-Null
    Copy-Item -LiteralPath $punctSrc -Destination (Join-Path $hubDst $punctRepo) -Recurse -Force
}

$cfg = [ordered]@{
    version   = 1
    providers = @()
    keys      = [ordered]@{}
    stt       = [ordered]@{ offline_only = $true; engine = $(if ($Lite) { 'whisper' } else { 'auto' }) }
    cleanup   = [ordered]@{ punctuate = $(if ($Lite) { 'off' } else { 'auto' }) }
    ui        = [ordered]@{ tray = $true; overlay = $true }
}
$json = $cfg | ConvertTo-Json -Depth 6
[IO.File]::WriteAllText((Join-Path $data 'config.json'), $json, (New-Object Text.UTF8Encoding($false)))

# 3. Памятка по-русски (UTF-8 с BOM, чтобы Блокнот не ломал кириллицу)
$readmeName = 'README-' + [string]::Join('', [char[]](0x043F,0x0435,0x0440,0x0435,0x043D,0x043E,0x0441)) + '.txt'
$readmeSrc = Join-Path $root 'packaging\README-perenos.txt'
if (-not (Test-Path -LiteralPath $readmeSrc)) { throw "Нет шаблона памятки: $readmeSrc" }
$text = [IO.File]::ReadAllText($readmeSrc, [Text.Encoding]::UTF8).Replace('{VERSION}', $version).Replace('{MODE}', $modeTitle).Replace('{MODE_NOTE}', $modeNote)
[IO.File]::WriteAllText((Join-Path $pkg $readmeName), $text, (New-Object Text.UTF8Encoding($true)))

# 4. Итог
Write-Host ("Папка пакета: {0} ({1} МБ)" -f $pkg, (Get-DirMB $pkg))
if (-not $NoZip) {
    $zipName = if ($Lite) { "dictum-$version-lite.zip" } else { "dictum-$version.zip" }
    $zip = Join-Path $OutDir $zipName
    if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip -Force }
    Write-Host 'Упаковываю zip...'
    Compress-Archive -LiteralPath $pkg -DestinationPath $zip -CompressionLevel Optimal
    Write-Host ("Zip: {0} ({1} МБ)" -f $zip, [math]::Round((Get-Item -LiteralPath $zip).Length / 1MB, 0))
}
