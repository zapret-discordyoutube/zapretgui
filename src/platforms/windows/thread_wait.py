"""Кого ждёт стоящий поток: какая программа держит и на каком вызове Windows он остановился.

Зависание окна без нашего кода в стеке в отчётах было одной строкой «внутри Qt или Windows»: 21 человек 27.12.2026, и ни
слова, Проводник это, видеодрайвер или антивирус. Здесь спрашивается то, что ядро знает и так: цепочка ожидания
(Wait Chain Traversal) и последний системный вызов. Поток при этом не останавливается и стек его не читается: на чтении
живого стека программа уже падала (log/live_stack.py). Оба вызова отпускают замок Python.
"""

from __future__ import annotations

import ctypes
import functools
from ctypes import wintypes

from platforms.windows.loaded import library

_NODES = 16  # столько звеньев цепочки Windows отдаёт за один раз
_ALL_KINDS = 0x1 | 0x4  # и чужие процессы, и критические секции (COM без особой подготовки не показывается)
_THREAD_NODE = 8
_KINDS = {1: "критическая секция", 2: "ответ окна", 3: "мьютекс", 4: "ответ службы", 5: "ответ COM", 6: "конец потока",
          7: "конец процесса", 9: "запуск COM", 11: "сеть", 12: "сетевой диск"}
_GET_CONTEXT_AND_QUERY = 0x0008 | 0x0800 | 0x0040
_LAST_SYSTEM_CALL = 21
_STUB = b"\x4c\x8b\xd1\xb8"  # mov r10, rcx; mov eax, <номер вызова>


class _Lock(ctypes.Structure):
    _fields_ = [("name", ctypes.c_ushort * 128), ("timeout", ctypes.c_longlong), ("alertable", ctypes.c_int32)]


class _Thread(ctypes.Structure):
    _fields_ = [("pid", ctypes.c_uint32), ("tid", ctypes.c_uint32), ("wait_ms", ctypes.c_uint32), ("switches", ctypes.c_uint32)]


class _What(ctypes.Union):
    _fields_ = [("lock", _Lock), ("thread", _Thread)]


class _Node(ctypes.Structure):
    _fields_ = [("kind", ctypes.c_uint32), ("status", ctypes.c_uint32), ("what", _What)]


class _LastCall(ctypes.Structure):
    _fields_ = [("argument", ctypes.c_void_p), ("number", ctypes.c_ushort), ("wait", ctypes.c_ulonglong)]


def _chain(thread_id: int) -> list[_Node]:
    advapi = library(__name__, "advapi32")
    advapi.OpenThreadWaitChainSession.restype = ctypes.c_void_p
    advapi.OpenThreadWaitChainSession.argtypes = [wintypes.DWORD, ctypes.c_void_p]
    advapi.CloseThreadWaitChainSession.argtypes = [ctypes.c_void_p]
    advapi.GetThreadWaitChain.argtypes = [
        ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
        ctypes.POINTER(wintypes.BOOL)]
    session = advapi.OpenThreadWaitChainSession(0, None)
    if not session:
        return []
    try:
        count, circle, nodes = wintypes.DWORD(_NODES), wintypes.BOOL(), (_Node * _NODES)()
        if not advapi.GetThreadWaitChain(session, 0, _ALL_KINDS, int(thread_id), count, nodes, circle):
            return []
        return list(nodes[: min(count.value, _NODES)])
    finally:
        advapi.CloseThreadWaitChainSession(session)


def _call_number(thread_id: int) -> int | None:
    """Номер системного вызова, в котором ждёт поток; None — поток не ждёт или Windows не сказала."""
    kernel32, ntdll = library(__name__, "kernel32"), library(__name__, "ntdll")
    kernel32.OpenThread.argtypes, kernel32.OpenThread.restype = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    query = ntdll.NtQueryInformationThread
    query.argtypes, query.restype = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, wintypes.ULONG, ctypes.c_void_p], ctypes.c_long
    handle = kernel32.OpenThread(_GET_CONTEXT_AND_QUERY, False, int(thread_id))
    if not handle:
        return None
    try:
        call = _LastCall()
        for size in (ctypes.sizeof(_LastCall), 16):  # до Windows 10 ответ короче
            if query(handle, _LAST_SYSTEM_CALL, ctypes.byref(call), size, None) == 0:
                return int(call.number)
        return None
    finally:
        kernel32.CloseHandle(handle)


def _exports(base: int):
    """Имена и адреса функций загруженной библиотеки, прямо из её заголовка в памяти."""
    def u32(at: int) -> int:
        return ctypes.c_uint32.from_address(base + at).value

    table = u32(u32(0x3C) + 0x88)
    count, functions, names, ordinals = (u32(table + shift) for shift in (0x18, 0x1C, 0x20, 0x24))
    for index in range(count):
        ordinal = ctypes.c_uint16.from_address(base + ordinals + 2 * index).value
        yield ctypes.string_at(base + u32(names + 4 * index)), base + u32(functions + 4 * ordinal)


@functools.lru_cache(maxsize=64)
def call_name(number: int) -> str:
    """Имя системного вызова в этой сборке Windows: номера у сборок разные, поэтому таблица читается на месте."""
    kernel32 = library(__name__, "kernel32")
    kernel32.GetModuleHandleW.argtypes, kernel32.GetModuleHandleW.restype = [wintypes.LPCWSTR], ctypes.c_void_p
    # вызовы окон и рисования начинаются с 0x1000 и живут в win32u, остальные — в ntdll
    base = kernel32.GetModuleHandleW("win32u.dll" if number >= 0x1000 else "ntdll.dll")
    if base:
        for name, at in _exports(base):
            if name.startswith(b"Nt") and ctypes.string_at(at, 8) == _STUB + number.to_bytes(4, "little"):
                return name.decode("ascii", "replace")
    return f"вызов {number:#x}"


def _program(pid: int) -> str:
    from platforms.windows.process_probe import iter_process_records_winapi

    name = next((name for one, name in iter_process_records_winapi() if one == pid), "")
    # без «.exe»: слова с точкой база отчётов считает адресами и прячет
    return name[:-4] if name.lower().endswith(".exe") else name or "неизвестная программа"


def waited_program(nodes, own_pid: int, program=_program) -> str:
    """Конец цепочки словами: «explorer (ответ окна)»; пусто — Windows не назвала никого, кроме самого потока."""
    kind = next((_KINDS[node.kind] for node in nodes if node.kind in _KINDS), "")
    others = [node.what.thread.pid for node in nodes[1:] if node.kind == _THREAD_NODE and node.what.thread.pid]
    if not others:
        return kind
    pid = others[-1]
    who = "другой поток программы" if pid == own_pid else program(pid)
    return f"{who} ({kind})" if kind else who


def waits_for(thread_id: int) -> str:
    """Чего ждёт поток, одной фразой: «explorer (ответ окна), NtUserMessageCall». Пусто — не ждёт или не узнать."""
    import os

    parts = []
    try:
        parts.append(waited_program(_chain(thread_id), os.getpid()))
    except Exception:
        pass
    try:
        number = _call_number(thread_id)
        parts.append("" if number is None else call_name(number))
    except Exception:
        pass
    return ", ".join(part for part in parts if part)


__all__ = ["call_name", "waited_program", "waits_for"]
