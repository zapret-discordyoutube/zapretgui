"""Сколько всего компьютер проспал с загрузки Windows: часы со сном минус часы без сна.

Время простоя программы (time.monotonic) включает сон, и без этой разницы пробуждение ноутбука выглядит как
зависание окна на часы (автоотчёты 2026-12-22: 101 «зависание» из 130 — сон или остановка всей программы).
"""

from __future__ import annotations

import sys


def slept_seconds() -> float | None:
    """None — узнать нельзя (не Windows или отказ системы)."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        from platforms.windows.loaded import library

        kernel32 = library("sleep_time", "kernel32")
        kernel32.GetTickCount64.restype = ctypes.c_ulonglong
        awake = ctypes.c_ulonglong()
        if not kernel32.QueryUnbiasedInterruptTime(ctypes.byref(awake)):
            return None
        return max(0.0, kernel32.GetTickCount64() / 1000.0 - awake.value / 1e7)
    except (AttributeError, OSError):
        return None
