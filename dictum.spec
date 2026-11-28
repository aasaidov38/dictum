# -*- mode: python ; coding: utf-8 -*-
# Два exe из одного анализа: dictum.exe (без консоли) и dictum-console.exe.
# DICTUM_LITE=1 — без torch/GigaAM/transformers (только faster-whisper).
import os
from PyInstaller.utils.hooks import collect_all, collect_submodules

LITE = os.environ.get("DICTUM_LITE") == "1"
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

pkgs = ["faster_whisper", "ctranslate2", "tokenizers", "av", "sounddevice", "_sounddevice_data"]
excludes = ["pytest", "matplotlib", "IPython", "notebook", "pandas", "scipy.tests", "tkinter.test",
            "pydoc_data", "pip", "onnx", "tensorboard"]
# unittest вырезать нельзя: его импортирует gigaam, без него движок отваливается
# и сборка silently работает только на whisper.

if not LITE:
    pkgs += ["gigaam", "hydra", "omegaconf", "sentencepiece", "pydub", "torch", "torchaudio"]
    hidden += ["transformers", "transformers.models.bert", "transformers.models.auto",
               "transformers.models.bert.modeling_bert", "transformers.models.bert.tokenization_bert",
               "huggingface_hub", "safetensors",
               "antlr4", "tqdm", "regex", "yaml"]
else:
    excludes += ["torch", "torchaudio", "transformers", "gigaam", "hydra", "omegaconf",
                 "sentencepiece", "pydub", "onnxruntime", "pyannote", "safetensors"]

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

# Один exe на всё. Второй (консольный) был копией первого с тем же архивом
# байткода внутри — это лишние 66 МБ. Диагностические команды работают через
# привязку к консоли вызывающего терминала: см. _attach_parent_console() в
# run_dictum.py.
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="dictum",
          debug=False, strip=False, upx=False, console=False)

coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="dictum")
