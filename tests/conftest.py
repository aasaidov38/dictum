"""Общие фикстуры: юнит-тесты не должны грузить настоящую модель пунктуации (~850 МБ)."""
from __future__ import annotations

import pytest

from dictum.cleanup import punctuate


@pytest.fixture(autouse=True)
def _no_real_punct_model(monkeypatch):
    """По умолчанию модели «нет»: pipeline молча остаётся на правилах.

    Тесты, которым нужна модель (или её заглушка), переопределяют `punctuate._load`.
    """
    def unavailable(*, local_only: bool = True):
        raise punctuate.PunctuateError("модель пунктуации отключена в тестах")

    monkeypatch.setattr(punctuate, "_load", unavailable)
    punctuate.reset()
    yield
    punctuate.reset()
