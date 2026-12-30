"""Small facts about this computer that only Windows can tell: the processor, Secure Boot, the path of a driver service."""

from __future__ import annotations

import os


def is_arm64() -> bool:
    """The computer itself is ARM64 (the program may run as x64 under emulation: ask Windows for the native machine)."""
    try:
        import ctypes

        process, native = ctypes.c_ushort(), ctypes.c_ushort()
        kernel = ctypes.windll.kernel32
        if kernel.IsWow64Process2(kernel.GetCurrentProcess(), ctypes.byref(process), ctypes.byref(native)):
            return native.value == 0xAA64  # IMAGE_FILE_MACHINE_ARM64
    except Exception:
        pass
    return "ARM64" in (os.environ.get("PROCESSOR_ARCHITECTURE", "") + os.environ.get("PROCESSOR_ARCHITEW6432", "")).upper()


def _read_machine_value(key_path: str, name: str):
    import winreg

    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path, 0, winreg.KEY_READ) as key:
        return winreg.QueryValueEx(key, name)[0]


def secure_boot_enabled() -> bool:
    """Secure Boot is on; False when it is off or this computer has none (no such key)."""
    try:
        return _read_machine_value(r"SYSTEM\CurrentControlSet\Control\SecureBoot\State", "UEFISecureBootEnabled") == 1
    except Exception:
        return False


def service_image_path(service_name: str) -> str:
    """The file a service or a driver starts from, as written in the registry; "" when there is no such service."""
    try:
        return str(_read_machine_value(rf"SYSTEM\CurrentControlSet\Services\{service_name}", "ImagePath") or "")
    except Exception:
        return ""


def processor_name() -> str:
    """The processor model as Windows names it; "" when it cannot be read."""
    try:
        name = _read_machine_value(r"HARDWARE\DESCRIPTION\System\CentralProcessor\0", "ProcessorNameString")
    except (ImportError, OSError):
        return ""
    return " ".join(str(name).split())[:60]
