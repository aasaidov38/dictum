# Синтез расширенного корпуса для замеров качества распознавания.
#
# Зачем отдельный: samples/ — маленький демонстрационный набор (8 фраз),
# на нём нельзя отличить «квантование ничего не испортило» от «повезло».
# Здесь фраз больше и они покрывают то, на чём русские модели чаще ошибаются:
# числа и даты, имена, термины, перечисления, оговорки, вопросы.
#
# Корпус в репозиторий не попадает (он в .dev и в .gitignore): это рабочий
# материал для замеров, а голос в каждой системе свой.
#
#   powershell -File tools\make_bench_corpus.ps1
#   powershell -File tools\make_bench_corpus.ps1 -Voice "Microsoft Irina" -OutDir .dev\bench-corpus
param(
    [string]$OutDir = ".dev\bench-corpus",
    [string]$Voice = "Microsoft Irina",
    [int]$Rate = 0
)

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Speech

$phrases = [ordered]@{
    "b01_numbers"   = "Заказ на сто двадцать три тысячи четыреста пятьдесят шесть рублей принят."
    "b02_date"      = "Встреча двадцать восьмого ноября в шестнадцать тридцать, аудитория триста два."
    "b03_names"     = "Позвони Марии Сергеевне и Сергею Игоревичу, они ждут подтверждения."
    "b04_terms"     = "Нужно обновить Docker-образ, пересобрать Kubernetes-манифест и прогнать миграции в PostgreSQL."
    "b05_list"      = "Купи молоко, хлеб, яйца, сыр и что-нибудь к чаю."
    "b06_question"  = "Ты сможешь прислать смету до вечера или лучше завтра утром?"
    "b07_selfcorr"  = "Отправь отчёт в среду, нет, лучше в четверг, после обеда."
    "b08_negation"  = "Он не подтвердил участие и не отказался, поэтому пока неясно."
    "b09_abbr"      = "Созвон по проекту в СКБ, обсуждаем ТЗ и ТЭО до конца недели."
    "b10_long"      = "Проверь, пожалуйста, журнал сборки: если там ошибка линковки, перезапусти конвейер, а если ошибка тестов, напиши в чат."
    "b11_commands"  = "Открой терминал, перейди в папку проекта и выполни установку зависимостей."
    "b12_money"     = "Бюджет вырос на семнадцать процентов и составил два миллиона восемьсот тысяч."
    "b13_time"      = "Начало в девять ноль ноль, конец примерно в половине шестого."
    "b14_route"     = "Езжай через мост, потом налево на светофоре и прямо до площади."
    "b15_deeplink"  = "Ссылка на задачу в трекере, номер тикета четыре тысячи двести семнадцать."
    "b16_enum"      = "Первое: согласовать сроки. Второе: зафиксировать бюджет. Третье: назначить ответственного."
    "b17_softening" = "Мне кажется, что стоит ещё раз посмотреть на этот график перед отправкой клиенту."
    "b18_quotes"    = "Он сказал цитата мы всё успеем конец цитаты и вышел из комнаты."
    "b19_pair"      = "Сравни сборку до и после оптимизации: время старта и потребление памяти."
    "b20_techmix"   = "Запусти файл run_dictum.py через виртуальное окружение и проверь вывод."
    "b21_polite"    = "Добрый день, подскажите, пожалуйста, когда будет готов договор."
    "b22_problem"   = "Пользователь жалуется, что после обновления диктовка вставляет текст с задержкой."
    "b23_numbers2"  = "Код ошибки пятьсот три, повторите попытку через тридцать секунд."
    "b24_summary"   = "Итого по встрече: релиз в пятницу, тесты к среде, документация после."
}

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$OutDir = (Resolve-Path $OutDir).Path
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
# Windows PowerShell 5.1 иногда не может выбрать голос, хотя он установлен
# («no matching voice»). Тогда берём первый русский из списка, иначе — текущий.
try {
    $synth.SelectVoice($Voice)
    Write-Host "Голос: $Voice"
} catch {
    $ru = $synth.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -like 'ru-*' } | Select-Object -First 1
    if ($ru) {
        $synth.SelectVoice($ru.VoiceInfo.Name)
        Write-Host "Голос '$Voice' недоступен, взят русский: $($ru.VoiceInfo.Name)"
    } else {
        Write-Warning "Русского голоса нет, остаётся текущий: $($synth.Voice.VoiceInfo.Name)"
    }
}
$synth.Rate = $Rate

foreach ($name in $phrases.Keys) {
    $text = $phrases[$name]
    $wav = Join-Path $OutDir "$name.wav"
    $txt = Join-Path $OutDir "$name.txt"
    $synth.SetOutputToWaveFile($wav)
    $synth.Speak($text)
    $synth.SetOutputToNull()
    [IO.File]::WriteAllText($txt, $text, (New-Object Text.UTF8Encoding($false)))
    Write-Host ("{0}: {1}" -f $name, $wav)
}
Write-Host ("Готово: {0} фраз в {1}" -f $phrases.Count, $OutDir)
