"""Масштаб экрана Windows: объявление DPI-aware и коэффициент системного масштаба."""

import ctypes

_declared = False


def enable_dpi_awareness():
    """Делает процесс DPI-aware. Вызывать до создания tk.Tk(); повторные вызовы безвредны."""
    global _declared
    if _declared:
        return
    _declared = True
    try:
        # 2 = PROCESS_PER_MONITOR_DPI_AWARE
        if ctypes.windll.shcore.SetProcessDpiAwareness(2) == 0:
            return
    except (AttributeError, OSError):
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except (AttributeError, OSError):
        pass


def scale_factor():
    """Системный масштаб: 1.0 на 100 %, 1.25 на 125 % и т. д."""
    try:
        dpi = ctypes.windll.user32.GetDpiForSystem()
    except (AttributeError, OSError):
        dpi = 0
    if not dpi:
        try:
            user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
            hdc = user32.GetDC(0)
            try:
                dpi = gdi32.GetDeviceCaps(hdc, 88)  # LOGPIXELSX
            finally:
                user32.ReleaseDC(0, hdc)
        except (AttributeError, OSError):
            dpi = 0
    return dpi / 96 if dpi else 1.0
