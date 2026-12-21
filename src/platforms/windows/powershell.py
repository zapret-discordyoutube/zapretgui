"""Windows PowerShell 5.1 по полному пути."""

from __future__ import annotations

import os


def powershell_exe() -> str:
    """Полный путь к powershell.exe в System32; нет файла — просто имя.

    Голое «powershell» Windows ищет по PATH, а у части людей PATH испорчен установщиками и
    «чистилками»: запуск падал с [WinError 2] (автоотчёты 2026-12-21, наблюдатель обновления).
    """
    from utils.subproc import get_system32_path

    path = os.path.join(get_system32_path(), "WindowsPowerShell", "v1.0", "powershell.exe")
    return path if os.path.isfile(path) else "powershell"
