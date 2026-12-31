# startup/kaspersky.py
from __future__ import annotations

from app_notifications import advisory_notification, notification_action
from config.runtime_layout import APPLICATION_PATHS
from utils.antivirus_probe import is_kaspersky_present
from utils.hidden_errors import hidden_error


def _resolve_kaspersky_paths() -> tuple[str, str]:
    """Возвращает путь к exe и рабочую папку приложения."""
    base_dir = str(APPLICATION_PATHS.root)
    # не sys.executable: собранная программа отвечает на него «python.exe», а такого файла нет, и до 22.0.1.104
    # в исключения Kaspersky советовали добавить именно его
    exe_path = str(APPLICATION_PATHS.executable)
    return exe_path, base_dir


def _check_kaspersky_antivirus() -> bool:
    """Проверяет наличие Kaspersky через WinAPI-процессы и uninstall-реестр."""
    try:
        return bool(is_kaspersky_present())
    except Exception:
        hidden_error()
        return False

def _check_kaspersky_warning_disabled():
    """
    Проверяет, отключено ли предупреждение о Kaspersky в settings.sqlite3.
    
    Returns:
        bool: True если предупреждение отключено, False если нет
    """
    try:
        from settings.store import get_kaspersky_warning_disabled

        return bool(get_kaspersky_warning_disabled())
    except Exception:
        hidden_error()
        return False

def _set_kaspersky_warning_disabled(disabled: bool) -> bool:
    """
    Сохраняет в settings.sqlite3 настройку отключения предупреждения о Kaspersky.
    
    Args:
        disabled: True для отключения предупреждения, False для включения
    """
    try:
        from settings.store import set_kaspersky_warning_disabled

        return bool(set_kaspersky_warning_disabled(bool(disabled)))
    except Exception:
        hidden_error()
        return False


def disable_kaspersky_warning_forever() -> bool:
    """Отключает дальнейшие предупреждения о Kaspersky."""
    return _set_kaspersky_warning_disabled(True)


def build_kaspersky_notification() -> dict | None:
    """Возвращает нормализованное неблокирующее событие для центра уведомлений."""
    if _check_kaspersky_warning_disabled():
        return None

    return _notification(
        "Обнаружен Kaspersky",
        "Обнаружен антивирус Kaspersky.\n"
        "Чтобы Zapret работал стабильнее, лучше добавить программу в исключения.\n"
        "{paths}"
        "Без исключения антивирус может мешать запуску и работе программы.",
        queue="startup",
        duration=20000,
    )


def build_kaspersky_stop_notification(seconds: float) -> dict | None:
    """Программа только что стояла целиком при свободных диске и процессоре, а на компьютере Kaspersky (log.pause_facts)."""
    if _check_kaspersky_warning_disabled():
        return None
    return _notification(
        f"Программа замерла на {max(1, round(seconds))} с",
        "Диск и процессор были свободны, так что её, скорее всего, остановил для проверки Kaspersky. Обход при этом работает.\n"
        "Чтобы это не повторялось, добавьте Zapret в исключения и доверенные программы Kaspersky:\n"
        "{paths}",
        queue="immediate",
        duration=-1,
    )


def _notification(title: str, content: str, *, queue: str, duration: int) -> dict:
    exe_path, base_dir = _resolve_kaspersky_paths()
    return advisory_notification(
        level="warning",
        title=title,
        content=content.replace("{paths}", f"Папка: {base_dir}\nФайл: {exe_path}\n").strip(),
        source="startup.kaspersky",
        queue=queue,
        duration=duration,
        dedupe_key="startup.kaspersky",
        slot="startup.kaspersky",
        buttons=[
            notification_action(
                "copy_text",
                "Копировать папку",
                value=base_dir,
                feedback_label="Путь к папке",
            ),
            notification_action(
                "copy_text",
                "Копировать exe",
                value=exe_path,
                feedback_label="Путь к exe",
            ),
            notification_action("disable_kaspersky_warning", "Не напоминать"),
        ],
    )
