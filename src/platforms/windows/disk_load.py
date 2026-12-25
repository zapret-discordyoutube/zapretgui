"""Насколько занят диск, на котором лежит программа, и сколько её страниц Windows читала с него.

Нужно журналу остановок: 2026-12-24 896 остановок из 2296 были при свободном процессоре, и отличить медленный диск от
антивируса было нечем. Счётчики отдаёт сам драйвер диска, прав администратора они не требуют; один замер — около 0,1 мс.
"""

from __future__ import annotations

import collections
import os
import sys
import time
from dataclasses import dataclass

_IOCTL_DISK_PERFORMANCE = 0x00070020
_IOCTL_STORAGE_QUERY_PROPERTY = 0x002D1400
_SEEK_PENALTY_PROPERTY = 7
_SHARE_READ_WRITE = 0x3
_OPEN_EXISTING = 3
_SYSTEM_PROCESS_INFORMATION = 5
_STATUS_INFO_LENGTH_MISMATCH = 0xC0000004


def _ask(path: str, code: int, question: bytes, answer_size: int) -> bytes:
    """Ответ драйвера диска, на котором лежит путь; пусто — сетевая папка, диск не отвечает или не Windows."""
    if sys.platform != "win32":
        return b""
    drive = os.path.splitdrive(os.path.abspath(path))[0]
    if len(drive) != 2:
        return b""
    try:
        import ctypes
        from ctypes import wintypes

        from platforms.windows.loaded import library

        kernel32 = library("disk_load", "kernel32")
        kernel32.CreateFileW.restype = ctypes.c_void_p
        kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                         wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
        kernel32.DeviceIoControl.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                             ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        # доступ 0: содержимое диска не открывается, только вопросы драйверу
        handle = kernel32.CreateFileW(f"\\\\.\\{drive}", 0, _SHARE_READ_WRITE, None, _OPEN_EXISTING, 0, None)
        if handle in (None, ctypes.c_void_p(-1).value):
            return b""
        try:
            asked = ctypes.create_string_buffer(question, max(1, len(question)))
            answer, size = ctypes.create_string_buffer(answer_size), wintypes.DWORD()
            if not kernel32.DeviceIoControl(handle, code, asked if question else None, len(question),
                                            answer, answer_size, ctypes.byref(size), None):
                return b""
            return answer.raw[: size.value]
        finally:
            kernel32.CloseHandle(handle)
    except (AttributeError, OSError):
        return b""


def disk_counters(path: str) -> dict:
    """Поля для log.pause_facts.Reading: часы диска, его простой, чтения и записи: сколько раз и время на них (секунды)."""
    return _parse_performance(_ask(path, _IOCTL_DISK_PERFORMANCE, b"", 256))


def _parse_performance(raw: bytes) -> dict:
    # DISK_PERFORMANCE: BytesRead, BytesWritten, ReadTime, WriteTime, IdleTime — по 8 байт, ReadCount, WriteCount,
    # QueueDepth, SplitCount — по 4, QueryTime — 8
    if len(raw) < 64:
        return {}

    def number(offset: int, size: int) -> int:
        return int.from_bytes(raw[offset : offset + size], "little")

    return {"disk_clock": number(56, 8) / 1e7, "disk_idle": number(32, 8) / 1e7,
            "disk_reads": number(40, 4), "disk_read_time": number(16, 8) / 1e7,
            "disk_writes": number(44, 4), "disk_write_time": number(24, 8) / 1e7, "disk_written": number(8, 8)}


def disk_kind(path: str) -> str:
    """«жёсткий диск», «SSD» или пусто, если диск не сказал."""
    question = _SEEK_PENALTY_PROPERTY.to_bytes(4, "little") + bytes(8)
    return _parse_seek_penalty(_ask(path, _IOCTL_STORAGE_QUERY_PROPERTY, question, 64))


def _parse_seek_penalty(raw: bytes) -> str:
    if len(raw) < 9:
        return ""
    return "жёсткий диск" if raw[8] else "SSD"


def pages_read_from_disk() -> int | None:
    """Сколько раз с запуска программа ждала чтения своей памяти с диска. Около 7 мс: спрашивать только при остановке."""
    table = process_table()
    return _own_hard_faults(table.raw, os.getpid()) if table is not None else None


@dataclass(frozen=True)
class ProcessTable:
    """Ответ Windows обо всех процессах как есть; разбирается, только когда понадобился. base — адрес, от которого
    отсчитаны указатели на имена внутри него."""

    raw: bytes
    base: int
    at: float


def process_table() -> ProcessTable | None:
    """Около 7 мс, и почти всё это время общий замок Python свободен."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        from platforms.windows.loaded import library

        query = library("disk_load", "ntdll").NtQuerySystemInformation
        query.restype = ctypes.c_ulong
        size, needed = 1 << 20, ctypes.c_ulong()
        for _attempt in range(4):
            buffer = ctypes.create_string_buffer(size)
            status = query(_SYSTEM_PROCESS_INFORMATION, buffer, size, ctypes.byref(needed))
            if status != _STATUS_INFO_LENGTH_MISMATCH:
                break
            size = max(size * 2, needed.value + (1 << 16))
        if status != 0:
            return None
        return ProcessTable(ctypes.string_at(buffer, min(size, needed.value or size)), ctypes.addressof(buffer), time.monotonic())
    except (AttributeError, OSError):
        return None


def _processes(table: ProcessTable) -> dict[tuple[int, int], tuple[str, float, int]]:
    """(номер, время запуска) → (имя, занято процессора в секундах, прочитано и записано байт)."""
    # SYSTEM_PROCESS_INFORMATION: +32 время запуска, +40 и +48 время процессора, +56 длина имени, +64 указатель на него,
    # +80 номер, +232 и +240 прочитано и записано
    raw, offset, found = table.raw, 0, {}

    def number(at: int, size: int = 8) -> int:
        return int.from_bytes(raw[offset + at : offset + at + size], "little")

    while offset + 256 <= len(raw):
        start, length = number(64) - table.base, number(56, 2)
        name = raw[start : start + length].decode("utf-16-le", "replace") if 0 <= start < len(raw) else ""
        if number(80):  # 0 — простой процессора
            found[number(80), number(32)] = (name or "System", (number(40) + number(48)) / 1e7, number(232) + number(240))
        step = number(0, 4)
        if not step:
            break
        offset += step
    return found


def busiest(before: ProcessTable | None, after: ProcessTable | None, own_pid: int | None = None) -> str:
    """Какие программы между двумя таблицами заняли процессор и диск; пусто — никто заметно. Сама программа не
    называется: про неё замеры идут отдельно."""
    if before is None or after is None or after.at <= before.at:
        return ""
    seconds, was = after.at - before.at, _processes(before)
    own = os.getpid() if own_pid is None else own_pid
    cpu: collections.Counter = collections.Counter()
    moved: collections.Counter = collections.Counter()
    for key, (name, used, moved_bytes) in _processes(after).items():
        if key[0] == own:
            continue
        _name, used_before, bytes_before = was.get(key, (name, 0.0, 0))
        cpu[name] += max(0.0, used - used_before)
        moved[name] += max(0, moved_bytes - bytes_before)
    parts = []
    top = [f"{name} {used:.0f} с" for name, used in cpu.most_common(3) if used >= max(1.0, seconds * 0.25)]
    if top:
        parts.append("процессор — " + ", ".join(top))
    top = [f"{name} {size / (1 << 20):.0f} МБ" for name, size in moved.most_common(3) if size >= 20 << 20]
    if top:
        parts.append("чтение и запись — " + ", ".join(top))
    return f"за последние {seconds:.0f} с больше всех заняли: " + "; ".join(parts) if parts else ""


def _own_hard_faults(raw: bytes, pid: int) -> int | None:
    # SYSTEM_PROCESS_INFORMATION: +0 смещение следующей записи, +16 HardFaultCount, +80 номер процесса
    offset = 0
    while offset + 88 <= len(raw):
        if int.from_bytes(raw[offset + 80 : offset + 88], "little") == pid:
            return int.from_bytes(raw[offset + 16 : offset + 20], "little")
        step = int.from_bytes(raw[offset : offset + 4], "little")
        if not step:
            break
        offset += step
    return None


__all__ = ["ProcessTable", "busiest", "disk_counters", "disk_kind", "pages_read_from_disk", "process_table"]
