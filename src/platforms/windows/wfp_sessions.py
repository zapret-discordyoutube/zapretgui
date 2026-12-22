"""Временные сеансы платформы фильтрации Windows (fwpuclnt.dll): только чтение, для строки журнала о фильтрах WinDivert."""

from __future__ import annotations

import ctypes

_SESSION_FLAG_DYNAMIC = 0x1
_MAX_SESSIONS = 512
_RPC_C_AUTHN_WINNT = 10


class _Session(ctypes.Structure):
    """FWPM_SESSION0 (fwpmtypes.h)."""

    _fields_ = [
        ("key", ctypes.c_ubyte * 16), ("name", ctypes.c_wchar_p), ("description", ctypes.c_wchar_p), ("flags", ctypes.c_uint32),
        ("txn_wait", ctypes.c_uint32), ("pid", ctypes.c_uint32), ("sid", ctypes.c_void_p), ("user", ctypes.c_wchar_p),
        ("kernel", ctypes.c_int),
    ]


def dynamic_sessions() -> list[tuple[int, bool, str]]:
    """Временные сеансы WFP: (процесс, из ядра ли, имя). Фильтры движка живут ровно столько, сколько такой сеанс."""
    fwp = ctypes.WinDLL("fwpuclnt.dll")
    pointer, handle_type = ctypes.POINTER, ctypes.c_void_p
    fwp.FwpmEngineOpen0.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p, pointer(handle_type)]
    fwp.FwpmSessionCreateEnumHandle0.argtypes = [handle_type, ctypes.c_void_p, pointer(handle_type)]
    fwp.FwpmSessionEnum0.argtypes = [handle_type, handle_type, ctypes.c_uint32, pointer(pointer(pointer(_Session))), pointer(ctypes.c_uint32)]
    fwp.FwpmSessionDestroyEnumHandle0.argtypes = [handle_type, handle_type]
    fwp.FwpmFreeMemory0.argtypes = [pointer(ctypes.c_void_p)]
    fwp.FwpmFreeMemory0.restype = None
    fwp.FwpmEngineClose0.argtypes = [handle_type]
    for name in ("FwpmEngineOpen0", "FwpmSessionCreateEnumHandle0", "FwpmSessionEnum0", "FwpmSessionDestroyEnumHandle0", "FwpmEngineClose0"):
        getattr(fwp, name).restype = ctypes.c_uint32

    def check(code: int, what: str) -> None:
        if code:
            raise OSError(f"{what}: 0x{code:08X}")

    engine, listing = handle_type(), handle_type()
    check(fwp.FwpmEngineOpen0(None, _RPC_C_AUTHN_WINNT, None, None, ctypes.byref(engine)), "FwpmEngineOpen0")
    try:
        check(fwp.FwpmSessionCreateEnumHandle0(engine, None, ctypes.byref(listing)), "FwpmSessionCreateEnumHandle0")
        try:
            entries, count = pointer(pointer(_Session))(), ctypes.c_uint32()
            check(fwp.FwpmSessionEnum0(engine, listing, _MAX_SESSIONS, ctypes.byref(entries), ctypes.byref(count)), "FwpmSessionEnum0")
            try:
                found = [entries[i].contents for i in range(count.value)]
                return [(int(s.pid), bool(s.kernel), str(s.name or "")) for s in found if s.flags & _SESSION_FLAG_DYNAMIC]
            finally:
                fwp.FwpmFreeMemory0(ctypes.cast(ctypes.byref(entries), pointer(ctypes.c_void_p)))
        finally:
            fwp.FwpmSessionDestroyEnumHandle0(engine, listing)
    finally:
        fwp.FwpmEngineClose0(engine)


__all__ = ["dynamic_sessions"]
