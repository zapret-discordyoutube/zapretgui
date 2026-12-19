# winws_runtime/health/windivert_auto_fix.py
"""Безопасные auto-fix действия для проблем WinDivert."""

import subprocess
from typing import Tuple


def execute_windivert_auto_fix(action: str) -> Tuple[bool, str]:
    """Execute an auto-fix action. Returns (success, message)."""
    if action == "enable_adapters":
        return _fix_enable_adapters()
    elif action == "enable_bfe":
        return _fix_enable_bfe()
    elif action == "cleanup_driver":
        return _fix_cleanup_driver()
    elif action == "reset_driver_service":
        return _fix_reset_driver_service()
    elif action == "driver_blocklist_off":
        return _fix_driver_blocklist_off()
    return False, f"Неизвестное действие: {action}"


# Код 1275 «драйвер заблокирован» (владелец 2026-12-19: «чтобы программа сама это исправляла»). Две причины:
# 1. служба драйвера с нашим именем осталась от другой копии программы и указывает на чужой, старый файл драйвера,
#    который Windows уже не пускает: служба удаляется, winws создаёт её заново на свой файл (без вопросов, повтор
#    запуска сразу);
# 2. Windows сама не пускает драйвер: включён «Список блокировки уязвимых драйверов Майкрософт» (Безопасность
#    Windows → Безопасность устройства → Изоляция ядра). Это настройка безопасности, поэтому только по кнопке
#    «Исправить», и после неё нужна перезагрузка.
_BLOCKLIST_KEY = r"HKLM\SYSTEM\CurrentControlSet\Control\CI\Config"


def foreign_own_driver_service() -> str:
    """Путь драйвера, на который указывает наша служба драйвера, если это не наш файл; иначе ""."""
    try:
        import winreg

        from winws_runtime.engine.driver import OWN_DRIVER_SERVICE_NAME
        from winws_runtime.health.launch_conflicts import _is_own_path, _normalize_service_image_path

        key_path = rf"SYSTEM\CurrentControlSet\Services\{OWN_DRIVER_SERVICE_NAME}"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path, 0, winreg.KEY_READ) as key:
            image_path, _ = winreg.QueryValueEx(key, "ImagePath")
        path = _normalize_service_image_path(image_path)
        return "" if not path or _is_own_path(path) else path
    except Exception:
        return ""


def _fix_reset_driver_service() -> Tuple[bool, str]:
    """Удаляет службу драйвера, оставшуюся от другой копии программы (её создаст заново наш winws)."""
    try:
        from winws_runtime.engine.driver import OWN_DRIVER_SERVICE_NAME

        foreign = foreign_own_driver_service()
        if not foreign:
            return False, "Служба драйвера уже указывает на файл этой программы"
        subprocess.run(["sc", "stop", OWN_DRIVER_SERVICE_NAME], capture_output=True, timeout=10, creationflags=0x08000000)
        result = subprocess.run(
            ["sc", "delete", OWN_DRIVER_SERVICE_NAME], capture_output=True, text=True, timeout=10, creationflags=0x08000000
        )
        if result.returncode == 0:
            return True, f"Убрана служба драйвера от другой копии программы ({foreign}). Запускаю снова"
        return False, f"Не удалось убрать службу драйвера: {(result.stdout or result.stderr or '').strip()[:200]}"
    except Exception as e:
        return False, f"Ошибка: {e}"


def _fix_driver_blocklist_off() -> Tuple[bool, str]:
    """Выключает «Список блокировки уязвимых драйверов Майкрософт» (нужна перезагрузка)."""
    try:
        result = subprocess.run(
            ["reg", "add", _BLOCKLIST_KEY, "/v", "VulnerableDriverBlocklistEnable", "/t", "REG_DWORD", "/d", "0", "/f"],
            capture_output=True, text=True, timeout=10, creationflags=0x08000000,
        )
        if result.returncode == 0:
            return True, (
                "«Список блокировки уязвимых драйверов» выключен. Перезагрузите компьютер — после перезагрузки "
                "обход запустится. Если и тогда не запустится, выключите «Целостность памяти» в разделе "
                "«Изоляция ядра» (Безопасность Windows → Безопасность устройства)"
            )
        return False, f"Не удалось изменить настройку: {(result.stderr or result.stdout or '').strip()[:200]}"
    except Exception as e:
        return False, f"Ошибка: {e}"


def _fix_enable_adapters() -> Tuple[bool, str]:
    """Try to enable disabled network adapters."""
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-NetAdapter -Physical | Where-Object {$_.Status -eq 'Disabled'} | Enable-NetAdapter -Confirm:$false"],
            capture_output=True, text=True, timeout=15,
            creationflags=0x08000000,
        )
        if result.returncode == 0:
            return True, "Сетевые адаптеры включены. Попробуйте запустить снова"
        return False, f"Не удалось включить адаптеры: {result.stderr[:200]}"
    except Exception as e:
        return False, f"Ошибка: {e}"


def _fix_enable_bfe() -> Tuple[bool, str]:
    """Enable and start Base Filtering Engine service."""
    try:
        subprocess.run(
            ["sc", "config", "BFE", "start=", "auto"],
            capture_output=True, timeout=5, creationflags=0x08000000,
        )
        result = subprocess.run(
            ["net", "start", "BFE"],
            capture_output=True, text=True, timeout=10, creationflags=0x08000000,
        )
        if result.returncode == 0 or "already been started" in (result.stderr or "").lower():
            return True, "Служба BFE запущена. Попробуйте запустить снова"
        return False, f"Не удалось запустить BFE: {result.stderr[:200]}"
    except Exception as e:
        return False, f"Ошибка: {e}"


def _fix_cleanup_driver() -> Tuple[bool, str]:
    """Останавливает свои winws и выгружает драйвер, если им никто не пользуется."""
    try:
        from winws_runtime.runtime.system_ops import (
            ensure_windivert_driver_startable_runtime,
            release_windivert_driver_runtime,
            stop_own_winws_processes_runtime,
        )

        if not stop_own_winws_processes_runtime():
            return False, "Не удалось завершить процессы winws. Перезагрузите компьютер"

        released = release_windivert_driver_runtime()
        if released.stuck:
            return False, released.message

        preflight = ensure_windivert_driver_startable_runtime()
        if not preflight.ok:
            return False, preflight.message

        return True, "Драйвер WinDivert освобождён. Попробуйте запустить снова"
    except Exception as e:
        return False, f"Ошибка очистки драйвера WinDivert: {e}"
