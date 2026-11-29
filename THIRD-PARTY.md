# Сторонние компоненты

Код Dictum распространяется по лицензии MIT (см. [LICENSE](LICENSE)). Она не
распространяется на сторонние библиотеки и веса моделей: у них свои лицензии, и
при распространении сборки они сохраняют силу.

## Веса моделей

Веса не хранятся в репозитории: они скачиваются при установке и лежат в
установщике отдельно от кода. На них действуют лицензии их авторов.

| Модель | Назначение | Лицензия | Источник |
| --- | --- | --- | --- |
| GigaAM v3 | распознавание русской речи | MIT | https://huggingface.co/ai-sage/GigaAM-v3 |
| OpenAI Whisper | распознавание, запасной движок через faster-whisper | MIT | https://github.com/openai/whisper |
| `kontur-ai/sbert_punc_case_ru` | пунктуация и заглавные буквы | Apache-2.0 | https://huggingface.co/kontur-ai/sbert_punc_case_ru |

## Библиотеки в сборке

| Пакет | Лицензия | Зачем |
| --- | --- | --- |
| faster-whisper | MIT | распознавание через CTranslate2 |
| CTranslate2 | MIT | движок инференса для whisper |
| transformers | Apache-2.0 | модель пунктуации |
| PyTorch, torchaudio | BSD-3-Clause, BSD-2-Clause | инференс GigaAM и пунктуации |
| gigaam | MIT | обёртка над весами GigaAM |
| sentencepiece | Apache-2.0 | токенизация GigaAM |
| numpy | BSD-3-Clause | вычисления |
| sounddevice | MIT | запись с микрофона |
| pynput | LGPL-3.0 | глобальная горячая клавиша |
| pystray | LGPL-3.0 | значок в трее |
| Pillow | MIT-CMU (HPND) | значок и отрисовка виджета |
| pywin32 | PSF-2.0 | вставка текста, DPAPI, реестр |
| pydub | MIT | подготовка аудио |
| omegaconf, hydra-core | BSD-3-Clause, MIT | конфигурация GigaAM |
| antlr4-python3-runtime | BSD-3-Clause | зависимость hydra-core |
| Tcl/Tk (tkinter) | Tcl/Tk license, PSF | окно настроек |
| PyInstaller | GPL-2.0-or-later с исключением для загрузчика | сборка exe |
| pytest | MIT | тесты, только при разработке |

## LGPL

`pynput` и `pystray` распространяются по LGPL-3.0. Сборка — one-folder: их файлы
лежат в `_internal` отдельно, а не внутри единого exe, поэтому заменить их на
свои версии можно, не пересобирая программу. Тексты лицензий лежат в пакете, в
папке `licenses`: `LGPL-3.0.txt`, `GPL-3.0.txt` и (для компонентов под
Apache-2.0) `Apache-2.0.txt`.

## MIT и открытый код

MIT разрешает использовать, изменять и распространять код, в том числе в
закрытых продуктах, при условии сохранения текста лицензии и указания авторства.
Гарантий нет: программа предоставляется «как есть».
