"""Хранение ключей без админских прав: Windows DPAPI (шифрование под текущего юзера).

DPAPI не требует прав администратора и не требует отдельного мастер-пароля:
ключ шифруется профилем пользователя, скопировать файл на другую машину
и расшифровать — нельзя.
"""
from __future__ import annotations

import base64
import ctypes
import os
import sys
from ctypes import wintypes


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data: bytes) -> tuple[_DATA_BLOB, ctypes.Array]:
    buf = ctypes.create_string_buffer(data, len(data))
    return _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def available() -> bool:
    return sys.platform.startswith("win")


def protect(data: bytes, *, entropy: bytes = b"dictum") -> bytes:
    if not available():
        raise OSError("DPAPI доступен только на Windows")
    blob_in, _keep = _blob(data)
    ent, _keep2 = _blob(entropy)
    blob_out = _DATA_BLOB()
    ok = ctypes.windll.crypt32.CryptProtectData(
        ctypes.byref(blob_in), None, ctypes.byref(ent), None, None, 0, ctypes.byref(blob_out)
    )
    if not ok:
        raise OSError(f"CryptProtectData: {ctypes.GetLastError()}")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob_out.pbData)


def unprotect(data: bytes, *, entropy: bytes = b"dictum") -> bytes:
    if not available():
        raise OSError("DPAPI доступен только на Windows")
    blob_in, _keep = _blob(data)
    ent, _keep2 = _blob(entropy)
    blob_out = _DATA_BLOB()
    ok = ctypes.windll.crypt32.CryptUnprotectData(
        ctypes.byref(blob_in), None, ctypes.byref(ent), None, None, 0, ctypes.byref(blob_out)
    )
    if not ok:
        raise OSError(f"CryptUnprotectData: {ctypes.GetLastError()}")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob_out.pbData)


def encrypt_str(value: str) -> str:
    """Ключ -> строка для config.json. На не-Windows — явная пометка, без притворства."""
    if not value:
        return ""
    if available():
        return "dpapi:" + base64.b64encode(protect(value.encode("utf-8"))).decode("ascii")
    return "plain:" + base64.b64encode(value.encode("utf-8")).decode("ascii")


def decrypt_str(token: str) -> str:
    if not token:
        return ""
    if token.startswith("dpapi:"):
        return unprotect(base64.b64decode(token[6:])).decode("utf-8")
    if token.startswith("plain:"):
        return base64.b64decode(token[6:]).decode("utf-8")
    return token


def mask(key: str) -> str:
    if not key:
        return ""
    if len(key) <= 8:
        return "*" * len(key)
    return f"{key[:4]}…{key[-4:]}"
