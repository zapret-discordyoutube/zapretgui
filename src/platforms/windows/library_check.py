"""Библиотеки новой версии открываются заранее, чтобы антивирус проверил их не в тот миг, когда они понадобились.

Первый запуск после обновления: файлы на диске новые, и антивирус проверяет каждую библиотеку, когда программа её
загружает. На это время Windows держит замок загрузчика, а новый поток без него не начинается: вся программа стояла 5–28 с
при свободном процессоре и диске (17 остановок у 14 человек, 22.0.1.98–107; 15 из 17 — первый запуск новой версии).

Здесь каждую ещё не загруженную библиотеку открывают так же, как загрузчик (образ в памяти, SEC_IMAGE), но без него: пока
антивирус думает, ждёт один фоновый поток. Ответ антивирус помнит, и настоящая загрузка проходит сразу. Делается один раз на
версию: в другие запуски файлы уже проверены, а лишнее чтение мешало бы медленному диску.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from utils.hidden_errors import hidden_error

WORKERS = 3
SLOW_S = 0.5
STAMP_NAME = "libraries_checked.txt"
_SUFFIXES = (".pyd", ".dll")
# первыми — те, что программа загрузит через секунды после появления окна
_SOON = ("psutil", "_rust", "cryptography", "_ssl", "libssl", "libcrypto", "_asyncio", "_overlapped", "_socket", "_sqlite",
         "sqlite3", "_cffi", "_hashlib", "_queue", "_multiprocessing", "select", "unicodedata")
_state = ""


def state() -> str:
    """Чем занята проверка сейчас; пусто — версия запускается не впервые."""
    return _state


@dataclass
class LibraryCheck:
    """touch(путь) открывает библиотеку и отвечает, удалось ли."""

    touch: Callable[[str], bool]
    clock: Callable[[], float] = time.monotonic
    checked: int = 0
    refused: int = 0
    slow: list[tuple[float, str]] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def run(self, paths: Iterable[str], workers: int = WORKERS) -> float:
        """Открывает все файлы несколькими потоками; сколько секунд это заняло."""
        began, queue = self.clock(), list(paths)[::-1]

        def work() -> None:
            while True:
                with self._lock:
                    if not queue:
                        return
                    path = queue.pop()
                started = self.clock()
                done = self.touch(path)
                spent = self.clock() - started
                with self._lock:
                    self.checked += bool(done)
                    self.refused += not done
                    if spent >= SLOW_S:
                        self.slow.append((spent, os.path.basename(path)))

        helpers = [threading.Thread(target=work, name="library-check", daemon=True) for _ in range(max(0, workers - 1))]
        for helper in helpers:
            helper.start()
        work()
        for helper in helpers:
            helper.join()
        return self.clock() - began

    def report(self, seconds: float) -> str:
        text = f"Библиотеки новой версии открыты заранее: {self.checked} шт. за {seconds:.1f} с"
        if self.refused:
            text += f", не открылось {self.refused}"
        if self.slow:
            worst = ", ".join(f"{name} {spent:.1f} с" for spent, name in sorted(self.slow, reverse=True)[:4])
            text += f". Антивирус проверял дольше всего: {worst}"
        return text


def libraries_of(folder: Path) -> list[str]:
    """Библиотеки программы, сначала те, что понадобятся скоро."""
    found = [str(path) for path in Path(folder).rglob("*") if path.suffix.lower() in _SUFFIXES]
    return sorted(found, key=lambda path: (not any(word in os.path.basename(path).lower() for word in _SOON), path))


def is_first_start(stamp: Path, version: str) -> bool:
    """Эта версия здесь ещё не запускалась? Отметка пишется сразу: второй раз файлы не открываются, даже если выйти рано."""
    try:
        if stamp.read_text(encoding="utf-8").strip() == version:
            return False
    except (OSError, UnicodeDecodeError):
        pass
    try:
        stamp.parent.mkdir(parents=True, exist_ok=True)
        stamp.write_text(version, encoding="utf-8")
    except OSError:
        return False  # отметку не оставить — делать это при каждом запуске нельзя
    return True


def _windows_touch() -> Callable[[str], bool]:
    import ctypes
    from ctypes import wintypes

    from platforms.windows.loaded import library

    kernel32 = library("library_check", "kernel32")
    kernel32.CreateFileW.restype = ctypes.c_void_p
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                     wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    kernel32.CreateFileMappingW.restype = ctypes.c_void_p
    kernel32.CreateFileMappingW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
                                            wintypes.DWORD, wintypes.LPCWSTR]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    read_and_execute, share_all, open_existing = 0x00000001 | 0x00000020 | 0x00100000, 0x7, 3
    read_only_image = 0x02 | 0x01000000  # PAGE_READONLY | SEC_IMAGE

    def touch(path: str) -> bool:
        handle = kernel32.CreateFileW(path, read_and_execute, share_all, None, open_existing, 0, None)
        if handle in (None, ctypes.c_void_p(-1).value):
            return False
        try:
            image = kernel32.CreateFileMappingW(handle, None, read_only_image, 0, 0, None)
            if not image:
                return False
            kernel32.CloseHandle(image)
            return True
        finally:
            kernel32.CloseHandle(handle)

    return touch


def _work() -> None:
    global _state
    try:
        from config.build_info import APP_VERSION
        from config.runtime_layout import APPLICATION_PATHS
        from log.log import log

        if not is_first_start(APPLICATION_PATHS.tmp_dir / STAMP_NAME, str(APP_VERSION)):
            return
        _state = "первый запуск версии, антивирус ещё проверяет её библиотеки"
        check = LibraryCheck(_windows_touch())
        seconds = check.run(libraries_of(Path(os.path.dirname(os.path.abspath(sys.executable)))))
        _state = f"первый запуск версии, её библиотеки проверены за {seconds:.1f} с"
        log(check.report(seconds), "INFO")
        from reports.public import submit_feature

        submit_feature("startup", "library_check", "slow" if check.slow else "quick", ms=seconds * 1000)
    except Exception:  # помощь запуску не должна мешать запуску
        hidden_error()
        return


def start_library_check() -> None:
    if sys.platform == "win32":
        threading.Thread(target=_work, name="library-check", daemon=True).start()


__all__ = ["LibraryCheck", "is_first_start", "libraries_of", "start_library_check", "state"]
