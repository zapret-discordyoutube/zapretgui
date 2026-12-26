"""Single-instance on Windows: a named mutex finds the second start, a named
auto-reset event carries "show the window" to the running copy.

The mutex is one for the whole computer (``Global\\``), as the driver and the
engine are. A name without the prefix lives in one Windows session only: a copy
started by another user or by a service was not seen, both ran, and each closed
the engine of the other again and again (auto report ZAP-07CE, 2026-12-26). The
old name is taken too: a copy of an older version knows only that one.

The event is created right after the mutex, before Qt starts, so a signal from a
second copy started during loading is not lost (an auto-reset event stays
signalled until a wait consumes it).
"""

from __future__ import annotations

import threading
from typing import Callable

from platforms.base import WAIT_SIGNALLED, InstanceLock, run_show_watcher

ERROR_ACCESS_DENIED = 5
ERROR_ALREADY_EXISTS = 183
EVENT_MODIFY_STATE = 0x0002
WAIT_OBJECT_0 = 0
_INFINITE = 0xFFFFFFFF

SHOW_EVENT_NAME = "ZapretGUI_ShowWindowEvent"

assert WAIT_OBJECT_0 == WAIT_SIGNALLED


_kernel32_cache = None


def _kernel32():
    """An own library object: the error code is kept by ctypes itself right after the call. A separate GetLastError() may
    see a code that something in between (GetProcAddress, a library of an antivirus) has already changed."""
    global _kernel32_cache
    if _kernel32_cache is None:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateEventW.restype = wintypes.HANDLE
        kernel32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.OpenEventW.restype = wintypes.HANDLE
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        kernel32.ProcessIdToSessionId.argtypes = [wintypes.DWORD, wintypes.LPVOID]
        kernel32.GetCurrentProcessId.restype = wintypes.DWORD
        for name in ("SetEvent", "ReleaseMutex", "CloseHandle"):
            getattr(kernel32, name).argtypes = [wintypes.HANDLE]
        _kernel32_cache = kernel32
    return _kernel32_cache


def _names(name: str, kernel32) -> tuple[str, ...]:
    """In session 0 (services, a task that runs without a person) a name without a prefix is the same object as the global
    one: the second CreateMutexW would find our own mutex and the program would never open there."""
    session = _session_id(kernel32)
    return ("Global\\" + name,) if session == 0 else ("Global\\" + name, name)


def _session_id(kernel32) -> int | None:
    import ctypes

    session = ctypes.c_uint32()
    ok = kernel32.ProcessIdToSessionId(kernel32.GetCurrentProcessId(), ctypes.byref(session))
    return int(session.value) if ok else None


def _last_error() -> int:
    import ctypes

    return ctypes.get_last_error()


class WindowsSingleInstance:
    def __init__(self) -> None:
        self._show_event_handle: int | None = None

    def acquire(self, name: str) -> InstanceLock:
        kernel32 = _kernel32()
        handles: list[int] = []
        running = False
        for full_name in _names(name, kernel32):
            handle = kernel32.CreateMutexW(None, False, full_name)
            error = _last_error()
            if handle:
                handles.append(handle)
            # refused: it exists and belongs to a copy with other rights (another user, the system)
            running = running or error == (ERROR_ALREADY_EXISTS if handle else ERROR_ACCESS_DENIED)

        def release() -> None:
            while handles:
                handle = handles.pop()
                kernel32.ReleaseMutex(handle)
                kernel32.CloseHandle(handle)

        return InstanceLock(already_running=running, _release=release)

    def create_show_signal(self) -> bool:
        """The handle lives until the end of the process and the OS closes it at exit:
        an explicit CloseHandle while the watcher thread waits on it is undefined
        behaviour, and the watcher is a daemon thread that dies with the process.
        """
        if self._show_event_handle:
            return True
        handle = _kernel32().CreateEventW(None, False, False, SHOW_EVENT_NAME)
        self._show_event_handle = int(handle) if handle else None
        return self._show_event_handle is not None

    def signal_running_instance(self) -> bool:
        """False: the event does not exist (the first copy is an old version) or SetEvent failed."""
        kernel32 = _kernel32()
        handle = kernel32.OpenEventW(EVENT_MODIFY_STATE, False, SHOW_EVENT_NAME)
        if not handle:
            return False
        try:
            return bool(kernel32.SetEvent(handle))
        finally:
            kernel32.CloseHandle(handle)

    def start_show_watcher(
        self,
        callback: Callable[[], None],
        *,
        wait_fn: Callable[[], int] | None = None,
    ) -> threading.Thread | None:
        if wait_fn is None:
            handle = self._show_event_handle
            if not handle:
                return None
            kernel32 = _kernel32()

            def wait_fn() -> int:
                return kernel32.WaitForSingleObject(handle, _INFINITE)

        return run_show_watcher(callback, wait_fn)
