[CmdletBinding()]
param(
    [switch]$WithGigaAM,
    [switch]$WithPunctuation = $true,
    [switch]$NoPunctuation,
    [switch]$Force,
    [switch]$NoTests
)

$ErrorActionPreference = 'Stop'

function Test-Python313 {
    param([string]$Executable, [string[]]$Prefix = @())

    $ErrorActionPreference = 'Continue'
    & $Executable @Prefix -c 'import sys; sys.exit(sys.version_info[:2] != (3, 13))' 2>$null | Out-Null
    return ($LASTEXITCODE -eq 0)
}

function Invoke-Checked {
    param([string]$Executable, [string[]]$Arguments, [string]$Step)

    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Step failed (exit code $LASTEXITCODE). See the output above."
    }
}

$venv = Join-Path $PSScriptRoot '.venv'
$venvPython = Join-Path $venv 'Scripts\python.exe'
$venvPythonw = Join-Path $venv 'Scripts\pythonw.exe'
$cache = Join-Path $PSScriptRoot '.pipcache'
$previousCache = $env:PIP_CACHE_DIR
$previousNoInput = $env:PIP_NO_INPUT

Push-Location -LiteralPath $PSScriptRoot
try {
    $existing = Get-Item -LiteralPath $venv -Force -ErrorAction SilentlyContinue
    if ($existing -and ($existing.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'Refusing to use .venv because it is a symbolic link or junction.'
    }
    if ($existing -and -not $Force) {
        if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf) -or
            -not (Test-Path -LiteralPath $venvPythonw -PathType Leaf) -or
            -not (Test-Python313 $venvPython)) {
            throw 'Existing .venv is incomplete or does not use Python 3.13. Rerun install.ps1 with -Force.'
        }
        Write-Host 'Using the existing Python 3.13 virtual environment.'
    } else {
        $python = $null
        $prefix = @()
        $launcher = Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue
        $fallback = Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue
        if ($launcher -and (Test-Python313 $launcher.Source @('-3.13'))) {
            $python = $launcher.Source
            $prefix = @('-3.13')
        } elseif ($fallback -and (Test-Python313 $fallback.Source)) {
            $python = $fallback.Source
        }
        if (-not $python) {
            throw 'Python 3.13 is required. Download the Windows installer from https://www.python.org/downloads/windows/ and enable the Python launcher or add Python to PATH.'
        }

        if ($existing) {
            if ($existing.FullName -ne $venv) {
                throw 'Refusing to recreate .venv because its path is outside the expected location.'
            }
            Remove-Item -LiteralPath $venv -Recurse -Force -Confirm:$false
        }
        Write-Host 'Creating .venv with Python 3.13.'
        Invoke-Checked $python ($prefix + @('-m', 'venv', $venv)) 'Virtual environment creation'
    }

    $env:PIP_CACHE_DIR = $cache
    $env:PIP_NO_INPUT = '1'
    $pip = @('-m', 'pip', '--require-virtualenv', 'install')
    $installPunctuation = $WithPunctuation -and -not $NoPunctuation
    Write-Host 'Disk space for model weights: GigaAM ~450 MB, punctuation ~850 MB.'
    Write-Host 'The first use of a recognition engine downloads its model. The first daemon start may take longer.'
    Write-Host 'Installing base dependencies.'
    Invoke-Checked $venvPython ($pip + @('numpy', 'sounddevice', 'pynput', 'pywin32', 'faster-whisper', 'pystray', 'Pillow', 'pyinstaller', 'pytest')) 'Base dependency installation'

    if ($WithGigaAM) {
        Write-Host 'Installing GigaAM dependencies.'
        Invoke-Checked $venvPython ($pip + @('torch', 'torchaudio', 'sentencepiece', 'pydub', 'omegaconf', 'hydra-core', 'antlr4-python3-runtime==4.9.3')) 'GigaAM dependency installation'
        Invoke-Checked $venvPython ($pip + @('--no-deps', 'gigaam')) 'GigaAM installation'
    }

    if ($installPunctuation) {
        Write-Host 'Installing punctuation dependencies.'
        Invoke-Checked $venvPython ($pip + @('transformers', 'torch')) 'Punctuation dependency installation'
        Write-Host 'Downloading punctuation model weights from Hugging Face.'
        Invoke-Checked $venvPython @('-m', 'dictum.cleanup.punctuate', '--download') 'Punctuation model download'
    }

    if (-not $NoTests) {
        Write-Host 'Running tests.'
        Invoke-Checked $venvPython @('-m', 'pytest', 'tests') 'Tests'
    }

    Write-Host 'Dictum is ready. From the project directory:'
    Write-Host '  .\.venv\Scripts\python.exe -m dictum.cli mic          List microphones'
    Write-Host '  .\.venv\Scripts\python.exe -m dictum.cli mic <index>  Choose a microphone'
    Write-Host '  .\.venv\Scripts\python.exe -m dictum.cli check  Check live recognition'
    Write-Host '  .\dictum.bat                                  Start Dictum'
    Write-Host '  .\.venv\Scripts\python.exe -m dictum.cli engine auto  Enable automatic engine selection'
} finally {
    $env:PIP_CACHE_DIR = $previousCache
    $env:PIP_NO_INPUT = $previousNoInput
    Pop-Location
}
