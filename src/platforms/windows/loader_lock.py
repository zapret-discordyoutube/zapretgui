"""Свободен ли загрузчик библиотек Windows этой программы.

Пока один поток загружает библиотеку (антивирус проверяет её файл), Windows держит общий замок загрузчика: ни один
новый поток программы не начнёт работать, пока замок не отпустят. Кто в эту минуту создаёт поток и ждёт его, держа
общий замок Python, останавливает всю программу. Замер на win10 2026-12-24: загрузчик занят 2 с — программа стояла
1,53 с, с этой проверкой — 0,03 с.
"""

from __future__ import annotations

import ctypes
import sys

_TRY_ONLY = 0x2
_ACQUIRED = 1
_functions = None


def _load():
    ntdll = ctypes.WinDLL("ntdll")
    lock, unlock = ntdll.LdrLockLoaderLock, ntdll.LdrUnlockLoaderLock
    lock.argtypes = [ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_size_t)]
    lock.restype = ctypes.c_long
    unlock.argtypes = [ctypes.c_ulong, ctypes.c_size_t]
    unlock.restype = ctypes.c_long
    return lock, unlock


def loader_is_free() -> bool:
    """False — замок загрузчика держит другой поток. Не ждёт никогда; если узнать нельзя, считается свободным."""
    global _functions
    if sys.platform != "win32":
        return True
    try:
        if _functions is None:
            _functions = _load()
        lock, unlock = _functions
        state, cookie = ctypes.c_ulong(), ctypes.c_size_t()
        if lock(_TRY_ONLY, ctypes.byref(state), ctypes.byref(cookie)) != 0:
            return True
        if state.value != _ACQUIRED:
            return False
        unlock(0, cookie)
        return True
    except (AttributeError, OSError):
        return True


__all__ = ["loader_is_free"]
