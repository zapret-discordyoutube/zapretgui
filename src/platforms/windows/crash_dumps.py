"""Windows сама сохраняет маленький снимок памяти в момент падения программы (раздел LocalDumps).

Снимки лежат в папке журналов программы, не больше двух, читает их reports.minidump. Движку это не помогает: он
отказывается от лишних прав, и Windows не может его снять (проверено 2026-12-25); о своём падении он пишет сам, строки CRASH.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

_KEY = r"SOFTWARE\Microsoft\Windows\Windows Error Reporting\LocalDumps"
_COUNT, _MINI = 2, 1
# Nuitka отвечает на sys.executable «python.exe», и 22.0.1.103 просила снимки не для себя, а для чужих программ на Python
_WRONG_NAME = "python.exe"


def folder() -> Path:
    from config.runtime_layout import APPLICATION_PATHS

    return Path(APPLICATION_PATHS.crash_logs_dir) / "dumps"


def program_name() -> str:
    from config.runtime_layout import APPLICATION_PATHS

    return APPLICATION_PATHS.executable.name


def enable(names: tuple[str, ...], where: Path | None = None) -> bool:
    """Попросить Windows о снимках. Нужны права администратора; True — просьба записана."""
    import winreg

    target = where or folder()
    target.mkdir(parents=True, exist_ok=True)
    disable((_WRONG_NAME,), target)
    for name in names:
        access = winreg.KEY_READ | winreg.KEY_WRITE | winreg.KEY_WOW64_64KEY
        with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, f"{_KEY}\\{name}", 0, access) as key:
            winreg.SetValueEx(key, "DumpFolder", 0, winreg.REG_EXPAND_SZ, str(target))
            winreg.SetValueEx(key, "DumpCount", 0, winreg.REG_DWORD, _COUNT)
            winreg.SetValueEx(key, "DumpType", 0, winreg.REG_DWORD, _MINI)
    return True


def disable(names: tuple[str, ...], where: Path | None = None) -> None:
    """Убрать свою просьбу; запись другой копии программы (Dev рядом со Stable) остаётся."""
    import winreg

    for name in names:
        path = f"{_KEY}\\{name}"
        try:
            with winreg.OpenKeyEx(winreg.HKEY_LOCAL_MACHINE, path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
                owner = str(winreg.QueryValueEx(key, "DumpFolder")[0])
            if owner.casefold() == str(where or folder()).casefold():
                winreg.DeleteKeyEx(winreg.HKEY_LOCAL_MACHINE, path, winreg.KEY_WOW64_64KEY)
        except FileNotFoundError:
            continue


def find(name: str, *, pid: int = 0, not_before: float = 0.0, wait_s: float = 0.0, where: Path | None = None) -> Path | None:
    """Снимок падения этой программы: по номеру процесса или самый новый не старше ``not_before``."""
    until = time.monotonic() + wait_s
    while True:
        try:
            files = sorted((where or folder()).glob(f"{name}.{pid or '*'}.dmp"), key=lambda path: path.stat().st_mtime, reverse=True)
            files = [path for path in files if path.stat().st_mtime >= not_before]
        except OSError:
            files = []
        if files or time.monotonic() >= until:
            return files[0] if files else None
        time.sleep(0.5)


def take(path: Path | None) -> dict:
    """Прочитать снимок и удалить его: второй раз он не нужен, а весит до нескольких мегабайт."""
    if path is None:
        return {}
    from reports.minidump import read

    summary = read(path)
    try:
        os.remove(path)
    except OSError:
        pass
    return summary


def stack_text(summary: dict) -> str:
    return " < ".join(summary.get("stack") or [])


__all__ = ["disable", "enable", "find", "folder", "program_name", "stack_text", "take"]
