# Синтез эталонного корпуса русской речи через SAPI.
# Нужен, чтобы сравнивать распознаватели до появления живых записей:
# текст известен заранее, поэтому CER/WER считаются честно.
#
# Использование:
#   powershell -File tools\make_corpus.ps1 -OutDir samples -Voice "Microsoft Irina"
param(
    [string]$OutDir = "samples",
    [string]$Voice = "Microsoft Irina",
    [int]$Rate = 0
)

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Speech

$phrases = [ordered]@{
    "01_tasks"    = "Надо сделать три вещи: первое — проверить логи, второе — обновить конфиг, и третье — перезапустить сервис."
    "02_selfcorr" = "Слушай, ну я тут подумал и решил, что отчёт надо сдать не в пятницу, как договаривались, а в понедельник, потому что в пятницу у нас встреча с заказчиком."
    "03_clause"   = "Дом, который стоит на углу, продаётся."
    "04_filler"   = "Ну вот, короче, я посмотрел смету и там, э-э, не хватает трёх позиций."
    "05_clarify"  = "Я имею в виду не сегодня, а завтра после обеда."
    "06_names"    = "Отправь письмо Игорю Петровичу до шестнадцати тридцати и приложи акт сверки."
    "07_meeting"  = "В пятницу в десять утра созвон с командой разработки по поводу релиза."
    "08_terms"    = "Скачай документ из жиры и прикрепи его к задаче в трекере."
}

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
# .NET берёт путь от каталога процесса, а не от текущего положения PowerShell — фиксируем явно.
$OutDir = (Resolve-Path $OutDir).Path
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
$synth.SelectVoice($Voice)
$synth.Rate = $Rate

foreach ($name in $phrases.Keys) {
    $text = $phrases[$name]
    $wav = Join-Path $OutDir "$name.wav"
    $txt = Join-Path $OutDir "$name.txt"
    $synth.SetOutputToWaveFile($wav)
    $synth.Speak($text)
    $synth.SetOutputToNull()
    Set-Content -Path $txt -Value $text -Encoding utf8
    Write-Host ("{0,-14} {1,7:N0} байт  {2}" -f $name, (Get-Item $wav).Length, $text.Substring(0, [Math]::Min(48, $text.Length)))
}
$synth.Dispose()
Write-Host "Готово: $((Get-ChildItem $OutDir -Filter *.wav).Count) записей в $OutDir"
