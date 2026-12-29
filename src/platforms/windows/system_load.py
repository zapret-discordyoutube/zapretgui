"""Насколько занят компьютер: счётчики процессора всей системы, занятая память и обращения программы за памятью."""

from __future__ import annotations

import sys
from functools import lru_cache


@lru_cache(maxsize=1)
def _memory_type():
    """Один класс на программу: сторож окна спрашивает дважды в секунду, а каждый новый класс ctypes — круг объектов для сборки мусора."""
    import ctypes
    from ctypes import wintypes

    class _Memory(ctypes.Structure):
        _fields_ = [("length", wintypes.DWORD), ("load", wintypes.DWORD), ("rest", ctypes.c_ulonglong * 7)]

    return _Memory


def system_load() -> dict:
    """Поля для log.pause_facts.Reading; пусто — не Windows или система не сказала."""
    if sys.platform != "win32":
        return {}
    try:
        import ctypes

        from platforms.windows.loaded import library
        from platforms.windows.working_set import process_page_faults

        kernel32 = library("system_load", "kernel32")
        idle, kernel, user = ctypes.c_ulonglong(), ctypes.c_ulonglong(), ctypes.c_ulonglong()
        if not kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            return {}
        memory_type = _memory_type()
        memory = memory_type(length=ctypes.sizeof(memory_type))
        load = int(memory.load) if kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)) else None
        # время ядра у Windows уже включает простой
        return {"system_idle": idle.value / 1e7, "system_total": (kernel.value + user.value) / 1e7,
                "memory_percent": load, "page_faults": process_page_faults()}
    except (AttributeError, OSError):
        return {}


__all__ = ["system_load"]
