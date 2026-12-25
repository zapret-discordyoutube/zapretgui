"""Commands on Windows: a named pipe that only administrators and the system may open, never from another computer.

Zapret.exe runs elevated. A program of the same person without administrator rights has the Administrators group only as
"deny" in its token, so the pipe refuses it: a command must not become a way around UAC.
"""

from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes

PIPE_NAME = r"\\.\pipe\ZapretGUI_Commands"
# P: nothing is inherited. BA: administrators (elevated only), SY: the system.
PIPE_ACCESS = "D:P(A;;GA;;;BA)(A;;GA;;;SY)"

_PIPE_ACCESS_DUPLEX = 0x00000003
_FILE_FLAG_FIRST_PIPE_INSTANCE = 0x00080000
_PIPE_REJECT_REMOTE_CLIENTS = 0x00000008  # byte stream, blocking: both are zero
_PIPE_UNLIMITED_INSTANCES = 255
_BUFFER = 64 * 1024
_ERROR_ACCESS_DENIED = 5
_ERROR_BROKEN_PIPE = 109
_ERROR_NO_DATA = 232
_ERROR_PIPE_CONNECTED = 535
_INVALID_HANDLE = ctypes.c_void_p(-1).value
_SDDL_REVISION_1 = 1


class _SecurityAttributes(ctypes.Structure):
    _fields_ = [
        ("nLength", wintypes.DWORD),
        ("lpSecurityDescriptor", wintypes.LPVOID),
        ("bInheritHandle", wintypes.BOOL),
    ]


_api_cache = None


def _api():
    """Own library objects: the argument types set here must not leak into the shared ctypes.windll of the program."""
    global _api_cache
    if _api_cache is not None:
        return _api_cache
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32.CreateNamedPipeW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
    ]
    kernel32.CreateNamedPipeW.restype = wintypes.HANDLE
    kernel32.ConnectNamedPipe.argtypes = [wintypes.HANDLE, wintypes.LPVOID]
    kernel32.ConnectNamedPipe.restype = wintypes.BOOL
    kernel32.DisconnectNamedPipe.argtypes = [wintypes.HANDLE]
    kernel32.FlushFileBuffers.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
    for name in ("ReadFile", "WriteFile"):
        call = getattr(kernel32, name)
        call.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
        call.restype = wintypes.BOOL
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(wintypes.LPVOID), wintypes.LPVOID,
    ]
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
    _api_cache = (kernel32, advapi32)
    return _api_cache


def _last_error() -> OSError:
    return ctypes.WinError(ctypes.get_last_error())


class _Connection:
    def __init__(self, handle: int) -> None:
        self._handle = handle

    def recv(self, size: int) -> bytes:
        kernel32, _ = _api()
        size = min(int(size), _BUFFER)
        buffer = ctypes.create_string_buffer(size)
        got = wintypes.DWORD()
        if not kernel32.ReadFile(self._handle, buffer, size, ctypes.byref(got), None):
            if ctypes.get_last_error() in (_ERROR_BROKEN_PIPE, _ERROR_NO_DATA):
                return b""
            raise _last_error()
        return buffer.raw[: got.value]

    def send(self, data: bytes) -> None:
        kernel32, _ = _api()
        view = memoryview(data)
        while view:
            part = bytes(view[:_BUFFER])
            done = wintypes.DWORD()
            if not kernel32.WriteFile(self._handle, part, len(part), ctypes.byref(done), None):
                raise _last_error()
            view = view[done.value :]

    def close(self) -> None:
        handle, self._handle = self._handle, 0
        if not handle:
            return
        kernel32, _ = _api()
        kernel32.FlushFileBuffers(handle)  # waits until the caller has read the answer; a disconnect would drop the rest
        kernel32.DisconnectNamedPipe(handle)
        kernel32.CloseHandle(handle)


class WindowsCommandChannel:
    def __init__(self, name: str = PIPE_NAME) -> None:
        self._name = name
        self._next: int | None = None
        self._closed = threading.Event()

    def _create(self, *, first: bool) -> int:
        kernel32, advapi32 = _api()
        descriptor = wintypes.LPVOID()
        if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            PIPE_ACCESS, _SDDL_REVISION_1, ctypes.byref(descriptor), None
        ):
            raise _last_error()
        try:
            attributes = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), descriptor, False)
            mode = _PIPE_ACCESS_DUPLEX | (_FILE_FLAG_FIRST_PIPE_INSTANCE if first else 0)
            handle = kernel32.CreateNamedPipeW(
                self._name, mode, _PIPE_REJECT_REMOTE_CLIENTS, _PIPE_UNLIMITED_INSTANCES, _BUFFER, _BUFFER, 0, ctypes.byref(attributes)
            )
            if handle in (None, _INVALID_HANDLE):
                raise _last_error()
            return handle
        finally:
            kernel32.LocalFree(descriptor)

    def open(self) -> str:
        if self._next is not None:
            return ""
        try:
            # "first": a pipe of this name made earlier by somebody else must not get our commands
            self._next = self._create(first=True)
        except OSError as exc:
            if getattr(exc, "winerror", None) == _ERROR_ACCESS_DENIED:
                return "имя канала уже занято другой программой"
            return str(exc)
        self._closed.clear()
        return ""

    def accept(self) -> _Connection | None:
        kernel32, _ = _api()
        if self._closed.is_set():
            return None
        if self._next is None:
            self._next = self._create(first=False)
        handle = self._next
        if not kernel32.ConnectNamedPipe(handle, None):
            error = ctypes.get_last_error()
            if error == _ERROR_NO_DATA:  # the caller came and left before we looked
                kernel32.DisconnectNamedPipe(handle)
                return self.accept()
            if error != _ERROR_PIPE_CONNECTED:
                failure = _last_error()
                self._next = None
                kernel32.CloseHandle(handle)
                raise failure
        # The next door opens before this caller is served, so a second caller always finds one.
        self._next = None
        try:
            self._next = self._create(first=False)
        except OSError:
            pass  # accept() tries again
        return _Connection(handle)

    def connect(self) -> _Connection:
        raise OSError("на Windows команды отправляет exe\\zapret-cli.exe")

    def close(self) -> None:
        # The waiting thread is a daemon and dies with the process, like the "show window" watcher: closing a handle another
        # thread waits on is undefined behaviour.
        self._closed.set()


__all__ = ["PIPE_ACCESS", "PIPE_NAME", "WindowsCommandChannel"]
