# -*- mode: python ; coding: utf-8 -*-
# Один exe из одного анализа: dictum.exe (оконное приложение).
# Диагностические команды печатают в терминал через унаследованный stdout —
# см. _restore_std_streams() в run_dictum.py; отдельного консольного exe нет.
import os
from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = os.path.abspath(SPECPATH)

datas, binaries = [], []
hidden = [
    "pynput.keyboard._win32", "pynput.mouse._win32", "pynput._util.win32",
    "sounddevice", "_sounddevice_data",
    "pystray._win32", "PIL.Image", "PIL.ImageDraw", "PIL.ImageTk", "PIL._tkinter_finder",
    "numpy", "tkinter", "tkinter.ttk", "tkinter.font", "win32clipboard", "win32gui", "win32api", "win32con",
]
hidden += collect_submodules("dictum")
hidden += collect_submodules("pynput")

pkgs = ["faster_whisper", "ctranslate2", "tokenizers", "av", "sounddevice", "_sounddevice_data",
        "gigaam", "hydra", "omegaconf", "sentencepiece", "pydub", "torch", "torchaudio"]
hidden += ["transformers", "transformers.models.bert", "transformers.models.auto",
           "transformers.models.bert.modeling_bert", "transformers.models.bert.tokenization_bert",
           "huggingface_hub", "safetensors",
           "antlr4", "tqdm", "regex", "yaml"]
excludes = ["pytest", "matplotlib", "IPython", "notebook", "pandas", "scipy.tests", "tkinter.test",
            "pydoc_data", "pip", "onnx", "tensorboard",
            # Всё это нужно для обучения и torch.compile, а не для распознавания:
            # в архиве exe они занимали десятки мегабайт.
            "_pytest", "_pytest.*",
            "torch.testing", "torch.testing.*", "torch.utils.benchmark", "torch.utils.benchmark.*",
            "torch._inductor", "torch._inductor.*", "torch._functorch", "torch._functorch.*",
            "torch.distributed", "torch.distributed.*", "torch.multiprocessing", "torch.mp",
            # sympy, mpmath и networkx вырезать нельзя: их через torch подтягивает
            # transformers при импорте BertForTokenClassification — без sympy
            # пунктуация в собранном приложении не загружается (поймано на 0.2.3).
            "pygments", "pygments.*", "IL", "torchinfo", "torchvision", "torchtext",
            # kernels в сборке не нужен: transformers им подменяет слои BERT, а
            # PyInstaller не кладёт данные пакета — загрузка падает с «Cannot load
            # dependency data». Без kernels transformers идёт обычным путём PyTorch.
            "kernels", "kernels.*"]
# torchgen вырезать нельзя: его импортирует gigaam, без него основной движок
# в сборке недоступен и приложение молча уходит на whisper (проверено на 0.2.3).
# unittest вырезать нельзя: его импортирует gigaam, без него движок отваливается
# и сборка silently работает только на whisper.

for p in pkgs:
    try:
        d, b, h = collect_all(p)
    except Exception as e:  # пакет не установлен — пропускаем
        print(f"[spec] пропущен {p}: {e}")
        continue
    datas += d
    binaries += b
    hidden += h

a = Analysis(
    [os.path.join(ROOT, "run_dictum.py")],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden,
    hookspath=[],
    runtime_hooks=[],
    excludes=excludes,
    # Без PYZ: весь Python-код раскладывается рядом с _internal отдельными
    # .pyc. Раньше он лежал сжатым архивом внутри exe, и тот весил 69 МБ —
    # хотя никакого смысла в этом нет, потому что папка рядом и так есть.
    # Проверка на эталонных WAV гоняется в CI на том же артефакте.
    noarchive=True,
    # optimizer уровень 1: выкидывает assert, но сохраняет докстроки.
    optimize=1,
)
pyz = PYZ(a.pure)

exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="dictum",
          icon=os.path.join(ROOT, "packaging", "dictum.ico"),
          # Метаданные версии: ProductName/ProductVersion в ресурсе exe. Без них
          # файл не отличить от чужой сборки, а SignPath не может проверить, что
          # подписывается именно этот продукт и эта версия.
          version=os.path.join(ROOT, "packaging", "version_info.txt"),
          debug=False, strip=False, upx=False, console=False)

coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="dictum")
