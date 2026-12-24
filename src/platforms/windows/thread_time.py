"""Сколько процессора потратил один поток программы.

psutil для этого перечисляет потоки всей системы и всё это время держит общий замок Python: в отчётах 2026-12-24 на
этом вызове стояла вся программа (9 остановок). Здесь спрашивается один поток, и вызов замок отпускает.
"""

from __future__ import annotations

import ctypes

_QUERY_LIMITED_INFORMATION = 0x0800
_functions = None


def _load():
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    open_thread, close, times = kernel32.OpenThread, kernel32.CloseHandle, kernel32.GetThreadTimes
    open_thread.argtypes, open_thread.restype = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong], ctypes.c_void_p
    close.argtypes = [ctypes.c_void_p]
    times.argtypes = [ctypes.c_void_p] + [ctypes.POINTER(ctypes.c_ulonglong)] * 4
    return open_thread, close, times


def thread_cpu_seconds(native_id: int) -> float | None:
    """Процессорное время потока (программа и Windows за него), секунды; None — Windows не сказала."""
    global _functions
    if _functions is None:
        _functions = _load()
    open_thread, close, times = _functions
    handle = open_thread(_QUERY_LIMITED_INFORMATION, 0, int(native_id))
    if not handle:
        return None
    try:
        created, ended, kernel, user = (ctypes.c_ulonglong() for _ in range(4))
        if not times(handle, created, ended, kernel, user):
            return None
        return (kernel.value + user.value) / 1e7
    finally:
        close(handle)


__all__ = ["thread_cpu_seconds"]
