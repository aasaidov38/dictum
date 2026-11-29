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
            "pydoc_data", "pip", "onnx", "tensorboard"]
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
    noarchive=False,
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
