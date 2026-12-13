"""Dictum — портативная диктовка с осмысленной чисткой текста."""
from __future__ import annotations

import os

# transformers 5.x умеет подменять слои BERT готовыми ядрами из пакета kernels,
# а в собранном приложении данных этого пакета нет: загрузка модели пунктуации
# падала с «Cannot load dependency data». Обычный путь PyTorch работает всегда.
# Имён у переменной два: до 5.27 — USE_KERNELS, с 5.27 — USE_HUB_KERNELS
# (по умолчанию включено). Ставим оба и как можно раньше: transformers читает
# их при импорте, поэтому это единственное место, которое импортируется первым.
os.environ.setdefault("USE_KERNELS", "0")
os.environ.setdefault("USE_HUB_KERNELS", "0")

__version__ = "0.3.0"
