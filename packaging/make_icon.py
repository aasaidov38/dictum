"""Рисует иконку приложения (packaging/dictum.ico) тем же знаком, что в лотке.

Значок в лотке рисуется программно при каждом запуске (dictum/ui/tray.py):
тёмный круг и три вертикальные полосы — как у индикатора уровня. Здесь тот же
рисунок, но в файле и во всех размерах, которые нужны Windows: 16 (лоток и
список), 20/24 (масштабирование), 32/48 (панель задач и «Пуск»), 64/128, 256
(проводник и установщик).

    .\\.venv\\Scripts\\python.exe packaging\\make_icon.py
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "packaging" / "dictum.ico"

# Те же числа, что в tray._BARS и в координатной сетке 32×32.
BARS = (8.0, 17.0, 10.0)
BAR_WIDTH = 3.0
BAR_GAP = 3.0
RADIUS = 1.2
BG = "#101114"
ACCENT = "#ff5257"


def draw(size: int, scale: int = 8) -> Image.Image:
    canvas = size * scale
    image = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
    d = ImageDraw.Draw(image)
    d.ellipse((0, 0, canvas - 1, canvas - 1), fill=BG)
    u = canvas / 32.0
    total = len(BARS) * BAR_WIDTH + (len(BARS) - 1) * BAR_GAP
    left = (32.0 - total) / 2
    for index, height in enumerate(BARS):
        x = left + index * (BAR_WIDTH + BAR_GAP)
        top = 16.0 - height / 2
        d.rounded_rectangle((x * u, top * u, (x + BAR_WIDTH) * u, (top + height) * u),
                            radius=RADIUS * u, fill=ACCENT)
    return image.resize((size, size), Image.Resampling.LANCZOS)


def main(argv: list[str] | None = None) -> int:
    sizes = (16, 20, 24, 32, 48, 64, 128, 256)
    # ICO собираем из одного большого рисунка: PIL сам уменьшает его в каждый
    # размер, и все кадры получаются с одинаковым знаком.
    base = draw(256)
    base.save(OUT, format="ICO", sizes=[(s, s) for s in sizes])
    kb = OUT.stat().st_size / 1024
    print(f"{OUT} ({kb:.1f} КБ, размеры: {', '.join(str(s) for s in sizes)})")
    # Заодно PNG 256×256 — он нужен сайту и документации.
    png = OUT.with_suffix(".png")
    base.save(png, format="PNG")
    print(f"{png}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
