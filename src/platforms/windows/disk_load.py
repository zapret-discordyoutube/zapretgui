"""Насколько занят диск, на котором лежит программа, и сколько её страниц Windows читала с него.

Нужно журналу остановок: 2026-12-24 896 остановок из 2296 были при свободном процессоре, и отличить медленный диск от
антивируса было нечем. Счётчики отдаёт сам драйвер диска, прав администратора они не требуют; один замер — около 0,1 мс.
"""

from __future__ import annotations

import os
import sys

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

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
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
    """Поля для log.pause_facts.Reading: часы диска, его простой, число чтений и время на них (секунды)."""
    return _parse_performance(_ask(path, _IOCTL_DISK_PERFORMANCE, b"", 256))


def _parse_performance(raw: bytes) -> dict:
    # DISK_PERFORMANCE: BytesRead, BytesWritten, ReadTime, WriteTime, IdleTime — по 8 байт, ReadCount, WriteCount,
    # QueueDepth, SplitCount — по 4, QueryTime — 8
    if len(raw) < 64:
        return {}

    def number(offset: int, size: int) -> int:
        return int.from_bytes(raw[offset : offset + size], "little")

    return {"disk_clock": number(56, 8) / 1e7, "disk_idle": number(32, 8) / 1e7,
            "disk_reads": number(40, 4), "disk_read_time": number(16, 8) / 1e7}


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
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        query = ctypes.WinDLL("ntdll").NtQuerySystemInformation
        query.restype = ctypes.c_ulong
        size, needed = 1 << 20, ctypes.c_ulong()
        for _attempt in range(4):
            buffer = ctypes.create_string_buffer(size)
            status = query(_SYSTEM_PROCESS_INFORMATION, buffer, size, ctypes.byref(needed))
            if status != _STATUS_INFO_LENGTH_MISMATCH:
                break
            size = max(size * 2, needed.value + (1 << 16))
        return _own_hard_faults(buffer.raw, os.getpid()) if status == 0 else None
    except (AttributeError, OSError):
        return None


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


__all__ = ["disk_counters", "disk_kind", "pages_read_from_disk"]
