"""Почему стояла вся программа: замеры процессора и памяти и снимок потоков, снятый во время остановки.

Когда вместе с окном стоят и фоновые потоки, питоновский сторож сам не работает и видит только, что время прошло.
Причин три, и лечатся они по-разному:

* поток держал общий замок Python (GIL) и ждал чего-то снаружи;
* поток держал замок и считал;
* программу не пускала к процессору сама Windows: не хватало процессора, памяти или диска.

Отличает их снимок faulthandler: его пишет нативный поток без замка, поэтому он есть в первых двух случаях и отсутствует
в третьем. До 2026-12-22 файл снимка оставался на компьютере пользователя, и 120 таких остановок из 626 отчётов о
зависании не объяснялись ничем.
"""

from __future__ import annotations

import re
import sys
import time
from dataclasses import dataclass

# Снимок снимается через 8 секунд после последнего удара окна; короче этой остановки его отсутствие ничего не значит.
SNAPSHOT_EXPECTED_S = 10.0
_FRAMES_SHOWN = 3
_THREADS_SHOWN = 14
# вершина стека потока, который просто ждёт своей очереди
_WAITING = frozenset({"wait", "get", "sleep", "select", "_worker", "run_forever", "_run_once", "wait_fn", "_readerthread"})
_THREAD_RE = re.compile(r"^(?:Current thread|Thread) (0x[0-9a-fA-F]+)(?: \[([^\]]*)\])? \(most recent call first\)")
_FRAME_RE = re.compile(r'^\s+File "([^"]*)", line (\d+) in (.+)$')


@dataclass(frozen=True)
class Reading:
    """Показания счётчиков в один момент; None — система не сказала."""

    process_cpu: float
    system_idle: float | None = None
    system_total: float | None = None
    memory_percent: int | None = None


def read() -> Reading:
    cpu = time.process_time()
    if sys.platform != "win32":
        return Reading(cpu)
    try:
        import ctypes
        from ctypes import wintypes

        class _Memory(ctypes.Structure):
            _fields_ = [("length", wintypes.DWORD), ("load", wintypes.DWORD), ("rest", ctypes.c_ulonglong * 7)]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        idle, kernel, user = ctypes.c_ulonglong(), ctypes.c_ulonglong(), ctypes.c_ulonglong()
        if not kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            return Reading(cpu)
        memory = _Memory(length=ctypes.sizeof(_Memory))
        load = int(memory.load) if kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)) else None
        # время ядра у Windows уже включает простой
        return Reading(cpu, idle.value / 1e7, (kernel.value + user.value) / 1e7, load)
    except (AttributeError, OSError):
        return Reading(cpu)


def thread_lines(dump: str) -> list[str]:
    """Снимок faulthandler — по строке на поток: где он стоял. Ждущие своей очереди потоки пропущены."""
    threads: list[tuple[str, list[str], str]] = []
    for line in dump.splitlines():
        head = _THREAD_RE.match(line)
        if head:
            threads.append(((head[2] or "").strip() or head[1], [], ""))
            continue
        frame = _FRAME_RE.match(line)
        if frame and threads:
            name, places, top = threads[-1]
            if len(places) < _FRAMES_SHOWN:
                file = "/".join(frame[1].replace("\\", "/").split("/")[-2:])
                places.append(f"{file}:{frame[2]} {frame[3]}")
            threads[-1] = (name, places, top or frame[3].strip())
    lines = [f"  {name}: {' ← '.join(places)}" for name, places, top in threads if places and top not in _WAITING]
    more = len(lines) - _THREADS_SHOWN
    return lines[:_THREADS_SHOWN] + ([f"  … и ещё потоков: {more}"] if more > 0 else [])


def verdict(gap: float, before: Reading, after: Reading, dump: str) -> tuple[str, str]:
    """(коротко для автоотчёта, фраза для журнала)."""
    used = max(0.0, after.process_cpu - before.process_cpu)
    facts = [f"программа заняла процессор на {used:.1f} с"]
    if None not in (before.system_total, after.system_total, before.system_idle, after.system_idle):
        total = after.system_total - before.system_total
        if total > 0:
            busy = 100.0 * (1.0 - (after.system_idle - before.system_idle) / total)
            facts.append(f"весь компьютер был занят на {max(0.0, min(100.0, busy)):.0f} %")
    if after.memory_percent is not None:
        facts.append(f"память занята на {after.memory_percent} %")
    if dump.strip():
        if used >= gap * 0.5:
            short, why = "поток считал и не отдавал управление", "один поток считал без остановки и не давал работать остальным"
        else:
            short, why = "поток ждал и не отдавал управление", "один поток чего-то ждал и не давал работать остальным"
    elif gap >= SNAPSHOT_EXPECTED_S:
        short = "программу остановила Windows"
        why = "стоял даже сторож Windows внутри программы: компьютеру не хватало процессора, памяти или диска, либо программу придержал антивирус"
    else:
        short, why = "причина не видна", "остановка короткая, снимка потоков нет"
    return short, f"{why} ({', '.join(facts)})"


__all__ = ["Reading", "SNAPSHOT_EXPECTED_S", "read", "thread_lines", "verdict"]
