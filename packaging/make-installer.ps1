<#
.SYNOPSIS
  Собирает установщик Dictum (Inno Setup) из готового пакета dist\dictum.
.DESCRIPTION
  Сначала (если не указан -SkipBuild) собирает пакет через build.ps1, затем
  компилирует packaging\installer.iss. Компилятор ищется в таком порядке:
  параметр -Iscc, переменная окружения DICTUM_ISCC, обычные места установки,
  .dev\tools\inno\app\ISCC.exe (portable, распаковывается без установки).
.PARAMETER SkipBuild
  Не пересобирать пакет: брать уже готовый dist\dictum.
.PARAMETER Quantized
  Передать build.ps1 -Quantized (сжатый whisper).
.PARAMETER Zip
  Дополнительно упаковать обычный zip рядом с установщиком.
.PARAMETER Iscc
  Путь к ISCC.exe, если он лежит не там, где ищется по умолчанию.
#>
[CmdletBinding()]
param(
    [switch]$SkipBuild,
    [switch]$Quantized,
    [switch]$Zip,
    [string]$Iscc = ''
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot | Split-Path -Parent
$iss = Join-Path $root 'packaging\installer.iss'
$pkg = Join-Path $root 'dist\dictum'

if (-not $SkipBuild) {
    $args = @('-NoZip')
    if ($Quantized) { $args += '-Quantized' }
    & (Join-Path $root 'build.ps1') @args
}
if (-not (Test-Path -LiteralPath (Join-Path $pkg 'dictum.exe'))) {
    throw "Нет пакета: $pkg (соберите build.ps1)"
}

$version = (Select-String -LiteralPath (Join-Path $root 'dictum\__init__.py') `
        -Pattern '__version__\s*=\s*"([^"]+)"').Matches[0].Groups[1].Value

function Find-Iscc {
    if ($Iscc) { return $Iscc }
    if ($env:DICTUM_ISCC) { return $env:DICTUM_ISCC }
    # Настоящая установка важнее портативной распаковки: у распакованных
    # innoextract'ом файлов компилятор работает, а собранный им установщик
    # не запускается (проверено, код выхода 1 без окна).
    $candidates = @(
        "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
        "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
        "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
        "$env:ProgramFiles\Inno Setup 7\ISCC.exe",
        (Join-Path $root '.dev\tools\inno\app\ISCC.exe')
    )
    foreach ($c in $candidates) { if ($c -and (Test-Path -LiteralPath $c)) { return $c } }
    throw 'Не найден ISCC.exe (Inno Setup). Укажите -Iscc или переменную DICTUM_ISCC. Скачать: https://jrsoftware.org/isdl.php'
}

$iscc = Find-Iscc
Write-Host "Inno Setup: $iscc"
Write-Host "Версия: $version, пакет: $pkg"

& $iscc "/DAppVersion=$version" $iss
if ($LASTEXITCODE -ne 0) { throw "ISCC: ошибка компиляции (код $LASTEXITCODE)" }

$setup = Join-Path $root "dist\Dictum-$version-setup.exe"
if (-not (Test-Path -LiteralPath $setup)) { throw "Установщик не появился: $setup" }
$size = [math]::Round((Get-Item -LiteralPath $setup).Length / 1MB)
Write-Host ("Установщик: {0} ({1} МБ)" -f $setup, $size)

if ($Zip) {
    $zipPath = Join-Path $root "dist\Dictum-$version-portable.zip"
    if (Test-Path -LiteralPath $zipPath) { Remove-Item -LiteralPath $zipPath -Force }
    Write-Host 'Упаковываю переносимый zip...'
    Compress-Archive -LiteralPath $pkg -DestinationPath $zipPath -CompressionLevel Optimal
    Write-Host ("Zip: {0} ({1} МБ)" -f $zipPath, [math]::Round((Get-Item -LiteralPath $zipPath).Length / 1MB))
}
