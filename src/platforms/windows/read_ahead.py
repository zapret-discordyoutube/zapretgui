"""Чтение файлов программы с диска большими кусками в первые секунды запуска.

После включения компьютера файлов программы в памяти нет. Windows читает их, когда главный поток спотыкается о каждую
страницу: около 4700 отдельных походов на диск, и на обычном жёстком диске это десятки секунд без окна. Замер на win10
2026-12-24 с очищенным кэшем диска, по два раза: окно через 17,3 и 17,4 с, с чтением заранее (опытная программа со
стороны) через 6,7 и 8,1 с.

Фоновый поток смотрит, какие файлы программы уже подключены к процессу, и просит Windows прочитать каждый целиком
(PrefetchVirtualMemory). Память за программой это не закрепляет: страницы ложатся в общий кэш, система вправе их забрать.
Если файлы уже в памяти, просьба ничего не читает.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Iterable
from utils.hidden_errors import hidden_error

_MB = 1 << 20
# читается около 150 МБ: на компьютере, где свободной памяти почти нет, это вытеснило бы чужие страницы
MIN_FREE_BYTES = 700 * _MB
POLL_S = 0.05
QUIET_S = 8.0   # новых файлов столько секунд не было: программа загрузилась
LONGEST_S = 90.0

# что и когда подключилось: сторож зависаний называет это рядом с остановкой при запуске
_started_at: float | None = None
_arrivals: deque[tuple[float, str]] = deque(maxlen=600)
_watching = False


def is_watching() -> bool:
    """Подключения ещё записываются? После этого пустой ответ loaded_within ничего не значит."""
    return _watching


def since_start() -> float | None:
    """Секунд с запуска программы; None — чтение заранее не запускалось (не Windows)."""
    return None if _started_at is None else time.monotonic() - _started_at


def loaded_within(seconds: float) -> list[str]:
    """Имена библиотек, подключившихся за последние seconds секунд, по порядку."""
    edge = time.monotonic() - seconds
    return list(dict.fromkeys(name for at, name in _arrivals.copy() if at >= edge))


@dataclass
class ReadAhead:
    """modules() отдаёт (адрес, размер) подключённых файлов программы, prefetch(адрес, размер) просит их прочитать."""

    modules: Callable[[], Iterable[tuple[int, int]]]
    prefetch: Callable[[int, int], bool]
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    files: int = 0
    total_bytes: int = 0
    spent_s: float = 0.0
    refused: int = 0
    _seen: set[int] = field(default_factory=set)

    def step(self) -> bool:
        """Просит прочитать всё, что подключилось с прошлого раза; True — такое было."""
        fresh = [(start, size) for start, size in self.modules() if start not in self._seen]
        for start, size in fresh:
            self._seen.add(start)
            began = self.clock()
            done = self.prefetch(start, size)
            self.spent_s += self.clock() - began
            if done:
                self.files += 1
                self.total_bytes += size
            else:
                self.refused += 1
        return bool(fresh)

    def run(self) -> None:
        began = last = self.clock()
        while self.clock() - last < QUIET_S and self.clock() - began < LONGEST_S:
            if self.step():
                last = self.clock()
            self.wait()

    def wait(self) -> None:
        # своё имя нужно журналу: по нему видно, что поток ждёт (log.pause_facts.WAITING_FUNCTIONS). В 22.0.1.96 спящий
        # поток стоял первым среди виновников каждой толпы на запуске
        self.sleep(POLL_S)


def is_own_file(name: str, folder: str, full_name: Callable[[str], str]) -> bool:
    """Файл программы? Windows называет одну папку то «_internal», то «_INTER~1»: файлы, подключённые вместе с Zapret.exe,
    и файлы, подключённые из Python, приходят с разными именами. 22.0.1.96 сравнивала буквы, узнавала 24 МБ из 151 и
    пропускала сам Zapret.exe."""
    return (full_name(name) if "~" in name else name).lower().startswith(folder)


def _windows_calls():
    """Обе функции для ReadAhead или None (Windows 7: чтения заранее нет)."""
    import ctypes
    from ctypes import wintypes

    class ModuleInfo(ctypes.Structure):
        _fields_ = [("base", ctypes.c_void_p), ("size", wintypes.DWORD), ("entry", ctypes.c_void_p)]

    class MemoryRange(ctypes.Structure):
        _fields_ = [("address", ctypes.c_void_p), ("size", ctypes.c_size_t)]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ask = getattr(kernel32, "PrefetchVirtualMemory", None)
    if ask is None:
        return None
    ask.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, wintypes.ULONG]
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    # эти три читают список файлов процесса как чужую память и замка загрузчика Windows не берут: импорту модулей в главном
    # потоке они не мешают
    enum, name_of, info_of = kernel32.K32EnumProcessModules, kernel32.K32GetModuleFileNameExW, kernel32.K32GetModuleInformation
    enum.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    name_of.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.LPWSTR, wintypes.DWORD]
    info_of.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD]
    process = kernel32.GetCurrentProcess()

    def full_name(path: str) -> str:
        text = ctypes.create_unicode_buffer(1024)
        return text.value if 0 < kernel32.GetLongPathNameW(ctypes.c_wchar_p(path), text, len(text)) < len(text) else path

    folder = full_name(os.path.dirname(os.path.abspath(sys.executable))).lower() + os.sep
    handles, needed, name = (ctypes.c_void_p * 2048)(), wintypes.DWORD(), ctypes.create_unicode_buffer(1024)
    foreign: set[int] = set()   # файлы самой Windows: она держит их в памяти и без нас
    known: dict[int, int] = {}
    counted = 0

    def modules() -> list[tuple[int, int]]:
        nonlocal counted
        if not enum(process, handles, ctypes.sizeof(handles), ctypes.byref(needed)) or needed.value == counted:
            return []  # ничего не подключилось: список не перебирается, и окну этот поток не мешает
        counted, unnamed = needed.value, False
        for handle in handles[: min(len(handles), needed.value // ctypes.sizeof(ctypes.c_void_p))]:
            if not handle or handle in known or handle in foreign:
                continue
            info = ModuleInfo()
            if not name_of(process, handle, name, len(name)) or not info_of(process, handle, ctypes.byref(info), ctypes.sizeof(info)):
                unnamed = True
                continue  # файл как раз подключается: в следующий раз
            _arrivals.append((time.monotonic(), name.value.rsplit("\\", 1)[-1]))
            if is_own_file(name.value, folder, full_name):
                known[handle] = int(info.size)
            else:
                foreign.add(handle)
        if unnamed:
            counted = 0
        return list(known.items())

    def prefetch(start: int, size: int) -> bool:
        return bool(ask(process, 1, ctypes.byref(MemoryRange(start, size)), 0))

    return modules, prefetch


def _report(reader: ReadAhead) -> None:
    from log.log import log
    from platforms.windows.disk_load import disk_kind, pages_read_from_disk

    waits, kind = pages_read_from_disk(), disk_kind(sys.executable)
    text = f"Файлы программы прочитаны с диска заранее: {reader.files} шт., {reader.total_bytes // _MB} МБ, на это ушло {reader.spent_s:.1f} с"
    if reader.refused:
        text += f"; Windows отказала для {reader.refused}"
    if waits is not None:
        text += f". Своих страниц поднято из файлов по одной: {waits}"
    log(text + (f". Диск: {kind}" if kind else ""), "INFO")


def _work() -> None:
    global _watching
    try:
        from platforms.windows.working_set import available_physical_bytes

        free = available_physical_bytes()
        calls = _windows_calls()
        if calls is None or (free is not None and free < MIN_FREE_BYTES):
            return
        reader = ReadAhead(*calls)
        _watching = True
        try:
            reader.run()
        finally:
            _watching = False
        _report(reader)
    except Exception:  # помощь запуску не должна мешать запуску
        hidden_error()
        return


def start_read_ahead() -> None:
    global _started_at
    if sys.platform == "win32":
        _started_at = time.monotonic()
        threading.Thread(target=_work, name="read-ahead", daemon=True).start()


__all__ = ["ReadAhead", "is_watching", "loaded_within", "since_start", "start_read_ahead"]
