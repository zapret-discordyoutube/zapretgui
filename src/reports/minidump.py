"""Снимок падения, который Windows сохраняет сама (LocalDumps): что упало и кто это вызвал.

Нужен там, где молчат остальные: за 6 дней у 59 человек программа падала в потоке не из Python, и журнал Windows почти
всегда был пуст; движок у нескольких человек падал «в неизвестном модуле» (автоотчёты 2026-12-25). Из снимка берутся код
ошибки, модуль со смещением и модули из стека упавшего потока. Сам снимок остаётся на компьютере: в отчёт идут имена
модулей и смещения, а не память.
"""

from __future__ import annotations

import struct
from pathlib import Path

_THREADS, _MODULES, _MEMORY, _EXCEPTION = 3, 4, 5, 6
_MAX = 64 * 1024 * 1024
STACK_ROWS = 24


def _streams(data: bytes) -> dict[int, tuple[int, int]]:
    magic, _version, count, directory = struct.unpack_from("<4sIII", data, 0)
    if magic != b"MDMP" or count > 200:
        raise ValueError("not a minidump")
    found = {}
    for index in range(count):
        kind, size, rva = struct.unpack_from("<III", data, directory + index * 12)
        found.setdefault(kind, (rva, size))
    return found


def _modules(data: bytes, rva: int) -> list[tuple[int, int, str]]:
    (count,) = struct.unpack_from("<I", data, rva)
    rows = []
    for index in range(min(count, 2000)):
        base, size, _sum, _time, name_rva = struct.unpack_from("<QIIII", data, rva + 4 + index * 108)
        (length,) = struct.unpack_from("<I", data, name_rva)
        name = data[name_rva + 4: name_rva + 4 + min(length, 1024)].decode("utf-16-le", "replace")
        rows.append((base, size, name.replace("/", "\\").rsplit("\\", 1)[-1]))
    return sorted(rows)


def _place(modules, address: int) -> str:
    for base, size, name in modules:
        if base <= address < base + size:
            return f"{name}+{address - base:x}"
    return ""


def read(path: Path) -> dict:
    """{"code", "module", "offset", "address", "stack", "threads"} или {} — файл не разобрать."""
    try:
        if path.stat().st_size > _MAX:
            return {}
        data = path.read_bytes()
        streams = _streams(data)
        modules = _modules(data, streams[_MODULES][0]) if _MODULES in streams else []
        thread_id, _pad, code, _flags, _record, address = struct.unpack_from("<IIIIQQ", data, streams[_EXCEPTION][0])
        place = _place(modules, address)
        module, _, offset = place.partition("+")
        summary = {"code": f"{code:08x}", "module": module or "unknown", "offset": offset or f"{address:x}", "stack": [], "threads": 0}
        rva = streams[_THREADS][0]
        (count,) = struct.unpack_from("<I", data, rva)
        summary["threads"] = count
        for index in range(min(count, 5000)):
            row = rva + 4 + index * 48
            (tid,) = struct.unpack_from("<I", data, row)
            if tid != thread_id:
                continue
            _start, size, memory = struct.unpack_from("<QII", data, row + 24)
            # адреса возврата вперемешку с данными: точного стека без символов не собрать, но кто был внутри, видно
            stack: list[str] = []
            for at in range(memory, memory + min(size, 64 * 1024) - 7, 8):
                (value,) = struct.unpack_from("<Q", data, at)
                name = _place(modules, value) if value > 0x10000 else ""
                if name and (not stack or stack[-1] != name):
                    stack.append(name)
                if len(stack) >= STACK_ROWS:
                    break
            summary["stack"] = stack
        return summary
    except (OSError, ValueError, KeyError, struct.error, IndexError):
        return {}


__all__ = ["read"]
