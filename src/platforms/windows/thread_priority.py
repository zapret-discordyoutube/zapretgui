"""Поток, который должен отвечать сразу, даже когда процессор забит чужими программами.

Запасной сторож зависаний (faulthandler) живёт в своём потоке, и каждый перевзвод ждёт, пока этот поток проснётся и
закончится, — не отпуская общий замок Python. Обычно это доли миллисекунды. Когда все ядра заняты программами с
приоритетом выше обычного, Windows будит такой поток через секунды: замер на win10 28.12.2026 — до 9,7 с, и всё это время
стояла вся программа. С высоким приоритетом поток просыпается сразу, а работы у него — одна запись раз в зависание.

Номер своего потока faulthandler не говорит, поэтому он находится сравнением: какие потоки были до взвода и какие после.
Функции вызываются, не отпуская замок Python (PyDLL): другой поток Python между двумя списками появиться не может.
"""

from __future__ import annotations

import ctypes
import functools

from platforms.windows.loaded import library

_QUERY_LIMITED_AND_SET_LIMITED = 0x0800 | 0x0400
_TIME_CRITICAL = 15
_THIS_PROCESS = ctypes.c_void_p(-1)


@functools.lru_cache(maxsize=1)
def _functions():
    ntdll = ctypes.PyDLL("ntdll", handle=library(__name__, "ntdll")._handle)
    kernel32 = ctypes.PyDLL("kernel32", handle=library(__name__, "kernel32")._handle)
    following, number, close, priority = (
        ntdll.NtGetNextThread, kernel32.GetThreadId, kernel32.CloseHandle, kernel32.SetThreadPriority)
    following.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p]
    following.restype = ctypes.c_long
    number.argtypes, number.restype = [ctypes.c_void_p], ctypes.c_ulong
    close.argtypes = [ctypes.c_void_p]
    priority.argtypes, priority.restype = [ctypes.c_void_p, ctypes.c_int], ctypes.c_int
    return following, number, close, priority


def _each():
    """(ручка, номер) каждого потока программы; ручки закрывает вызвавший."""
    following, number, _close, _priority = _functions()
    handle = None
    while True:
        after = ctypes.c_void_p()
        if following(_THIS_PROCESS, handle, _QUERY_LIMITED_AND_SET_LIMITED, 0, 0, ctypes.byref(after)) != 0:
            return
        handle = after
        yield handle, number(handle)


def own_threads() -> frozenset[int]:
    """Номера потоков программы сейчас."""
    close, found = _functions()[2], []
    try:
        found.extend(_each())
        return frozenset(number for _handle, number in found)
    finally:
        for handle, _number in found:
            close(handle)


def hurry_new_thread(before: frozenset[int]) -> bool:
    """Поток, которого не было в ``before``, получает высший обычный приоритет. Двое новых — неизвестно, чей какой: никому."""
    _following, _number, close, priority = _functions()
    found = []
    try:
        found.extend(_each())
        fresh = [handle for handle, number in found if number not in before]
        return len(fresh) == 1 and bool(priority(fresh[0], _TIME_CRITICAL))
    finally:
        for handle, _number in found:
            close(handle)


__all__ = ["hurry_new_thread", "own_threads"]
