"""Чужие библиотеки внутри программы: антивирус, оверлей, «улучшатель» звука или экрана.

Они встраиваются во все процессы подряд, и падает от них кто попало. У ZAP-DF1A движок и программа самой Windows (icacls)
падали с одним кодом 0xC0000005 «в неизвестном модуле», и по отчёту не было видно, кто там сидит (автоотчёты 2026-12-25).
Библиотеки перечисляются по собственному процессу: что встроено в него, обычно встроено и в движок.
"""

from __future__ import annotations

import os
import sys
from typing import Callable, Iterable

_LIMIT = 12
# лежат в папке Windows и поставляются с ней, хотя издатель другой (win10, 22.0.1.104)
_WITH_WINDOWS = ("the icu project",)


def pick(paths: Iterable[str], own: str, windows: str, company: Callable[[str], str]) -> list[str]:
    """«имя (издатель)» для файлов не из папки программы и не от Microsoft; пути не называются: в них бывает имя человека."""
    own, windows = own.lower().rstrip("\\") + "\\", windows.lower().rstrip("\\") + "\\"
    found: list[str] = []
    for path in paths:
        low = path.lower()
        if low.startswith(own):
            continue
        maker = company(path).strip()
        if "microsoft" in maker.lower() or (low.startswith(windows) and maker.lower() in ("", *_WITH_WINDOWS)):
            continue
        row = f"{path.rsplit(chr(92), 1)[-1]} ({maker or 'издатель не указан'})"
        if row not in found:
            found.append(row)
    return found


def text() -> str:
    """Готовая фраза для журнала; пусто, если это не Windows или список не получен."""
    if sys.platform != "win32":
        return ""
    try:
        paths, long_name = _loaded()
        own = long_name(os.path.dirname(os.path.dirname(os.path.abspath(sys.executable))))
        rows = pick(map(long_name, paths), own, os.environ.get("SystemRoot") or r"C:\Windows", _company)
    except Exception as exc:
        return f"чужие библиотеки не перечислены: {type(exc).__name__}"
    more = f" и ещё {len(rows) - _LIMIT}" if len(rows) > _LIMIT else ""
    return "чужие библиотеки внутри программы: " + (", ".join(rows[:_LIMIT]) + more if rows else "нет")


def _loaded() -> tuple[list[str], Callable[[str], str]]:
    """Файлы, подключённые к этому процессу. Эти вызовы не берут замок загрузчика Windows (см. read_ahead)."""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    enum, name_of = kernel32.K32EnumProcessModules, kernel32.K32GetModuleFileNameExW
    enum.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    name_of.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.LPWSTR, wintypes.DWORD]
    process, handles, needed = kernel32.GetCurrentProcess(), (ctypes.c_void_p * 2048)(), wintypes.DWORD()
    if not enum(process, handles, ctypes.sizeof(handles), ctypes.byref(needed)):
        raise ctypes.WinError(ctypes.get_last_error())
    name, found = ctypes.create_unicode_buffer(1024), []
    for handle in handles[: min(len(handles), needed.value // ctypes.sizeof(ctypes.c_void_p))]:
        if handle and name_of(process, handle, name, len(name)):
            found.append(name.value)

    def long_name(path: str) -> str:
        full = ctypes.create_unicode_buffer(1024)
        return full.value if 0 < kernel32.GetLongPathNameW(ctypes.c_wchar_p(path), full, len(full)) < len(full) else path

    return found, long_name


def _company(path: str) -> str:
    """Издатель из сведений о файле; пусто, если их нет."""
    import ctypes
    from ctypes import wintypes

    version = ctypes.WinDLL("version")
    size = version.GetFileVersionInfoSizeW(ctypes.c_wchar_p(path), None)
    if not size:
        return ""
    data, value, length = ctypes.create_string_buffer(size), ctypes.c_void_p(), wintypes.UINT()
    if not version.GetFileVersionInfoW(ctypes.c_wchar_p(path), 0, size, data):
        return ""
    if not version.VerQueryValueW(data, "\\VarFileInfo\\Translation", ctypes.byref(value), ctypes.byref(length)) or length.value < 4:
        return ""
    language, page = (ctypes.c_ushort * 2).from_address(value.value)
    if not version.VerQueryValueW(data, f"\\StringFileInfo\\{language:04x}{page:04x}\\CompanyName", ctypes.byref(value), ctypes.byref(length)) or not length.value:
        return ""
    return ctypes.wstring_at(value.value, length.value).rstrip("\0")


__all__ = ["pick", "text"]
