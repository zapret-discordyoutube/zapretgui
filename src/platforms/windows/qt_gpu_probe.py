"""Qt does not ask the video card what it is when the program creates its window.

qwindows.dll (the part of Qt that makes windows) calls Direct3DCreate9 for the first ordinary window and again after every change
of the display or of the Windows settings. It wants one fact for windows drawn by OpenGL on laptops with two video cards
(QTBUG-50371, QWindowsWindow::forcedScreenForGLWindow in Qt 6.11). This program has no such windows.

The price is high: Direct3D loads the driver of the video card, and the driver checks the signatures of its own files with
cryptnet.dll, all in the thread of the window. Measured on a PC with a GTX 1650 on 2026-12-26: 138 ms and 11 libraries. In the reports
of 22.0.1.124 the same libraries stood in the starts where the window did not answer for 2.6 and 4.3 s with an idle processor.

Only the import table of qwindows.dll is changed: its slot of Direct3DCreate9 gets a function of Windows that answers 0 ("no
Direct3D"), and Qt goes on as on a computer without it. Direct3D itself and everybody else who uses it are not touched.
"""

from __future__ import annotations

import ctypes
import sys

_QT_WINDOWS_PLUGIN = "qwindows.dll"
_D3D_SDK_VERSION = 32
_PE32_PLUS = 0x20B
_IMPORT_DIRECTORY = 112 + 8  # the second entry of the data directories in a 64-bit optional header
_PAGE_READWRITE = 0x04


def import_slot(base: int, dll: str, function: str) -> int:
    """Address of the cell where the loaded library keeps the address of an imported function; 0 when it does not import it."""
    def number(address: int, kind=ctypes.c_uint32) -> int:
        return kind.from_address(address).value

    header = base + number(base + 0x3C) + 24
    if number(header, ctypes.c_uint16) != _PE32_PLUS:
        return 0
    entry = number(header + _IMPORT_DIRECTORY)
    while entry and (name := number(base + entry + 12)):
        if ctypes.string_at(base + name).decode("ascii", "replace").lower() == dll.lower():
            names, slots = number(base + entry), number(base + entry + 16)
            index = 0
            while names and (item := number(base + names + index * 8, ctypes.c_uint64)):
                # the top bit means "by number"; otherwise it is an offset of a 2-byte hint and the name
                if not item >> 63 and ctypes.string_at(base + item + 2) == function.encode():
                    return base + slots + index * 8
                index += 1
        entry += 20
    return 0


def _function_that_answers_zero() -> int:
    """isdigit(32): 32 is both the only argument of Direct3DCreate9 and the code of a space. No memory for code of our own is
    needed, antivirus programs look at such memory with suspicion."""
    function = ctypes.WinDLL("ucrtbase").isdigit
    function.argtypes, function.restype = [ctypes.c_uint], ctypes.c_void_p
    if function(_D3D_SDK_VERSION) is not None:  # a pointer of 0 comes from ctypes as None
        return 0
    return ctypes.cast(function, ctypes.c_void_p).value or 0


def skip_qt_gpu_probe() -> str:
    """Call after QApplication (it loads qwindows.dll) and before the first window. Returns why it was not done; empty: done."""
    if sys.platform != "win32":
        return "not Windows"
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetModuleHandleW.restype = ctypes.c_void_p
    kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
    kernel32.VirtualProtect.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32)]
    base = kernel32.GetModuleHandleW(_QT_WINDOWS_PLUGIN)
    if not base:
        return f"{_QT_WINDOWS_PLUGIN} не загружена"
    slot = import_slot(base, "d3d9.dll", "Direct3DCreate9")
    if not slot:
        return f"{_QT_WINDOWS_PLUGIN} не просит Direct3DCreate9"
    answer = _function_that_answers_zero()
    if not answer:
        return "нет функции, которая отвечает нулём"
    before = ctypes.c_uint32()
    if not kernel32.VirtualProtect(slot, 8, _PAGE_READWRITE, ctypes.byref(before)):
        return f"таблица закрыта от записи (код {ctypes.get_last_error()})"
    ctypes.c_uint64.from_address(slot).value = answer
    kernel32.VirtualProtect(slot, 8, before.value, ctypes.byref(before))
    return ""


__all__ = ["import_slot", "skip_qt_gpu_probe"]
