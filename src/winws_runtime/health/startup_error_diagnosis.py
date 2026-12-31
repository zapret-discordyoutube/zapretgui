# winws_runtime/health/startup_error_diagnosis.py
"""Диагностика исключений при запуске winws (диагноз + рекомендации)."""

import os
import re
import shutil
from typing import Optional

from log.log import log
from profile.launch_validation import NO_ENABLED_PROFILES, PROGRAM_CLOSES, launch_trouble_level
from settings.mode import EXE_NAME_WINWS1, EXE_NAME_WINWS2

from winws_runtime.health.antivirus_detection import _detect_active_antivirus
from winws_runtime.health.process_monitor import _find_process_pid_by_name_winapi
from utils.hidden_errors import hidden_error


def publish_startup_diagnosis(diagnosis: str) -> str:
    """Пишет диагноз в журнал одним блоком и отдаёт одну строку для UI.

    Каждая строка уровня ERROR превращается в отдельное всплывающее
    уведомление, поэтому построчная печать многострочного диагноза заваливала
    пользователя четырьмя тостами про одну и ту же ошибку. Детали остаются в
    журнале, наружу идёт единственная строка — её публикует вызывающий код.
    """
    text = str(diagnosis or "").strip()
    if not text:
        return ""
    log(text, "INFO" if launch_trouble_level(text) == "INFO" else "WARNING")
    return diagnosis_sentence(text)


_REFUSED_BY_ANTIVIRUS = "АНТИВИРУС НЕ ДАЛ ЗАПУСТИТЬ ФАЙЛ"


def refused_by_antivirus(reason: str | None) -> bool:
    """Причина отказа (диагноз или его строка для человека) — антивирус: повторный запуск ничего не даст."""
    return _REFUSED_BY_ANTIVIRUS.casefold() in str(reason or "").casefold()


def diagnosis_sentence(diagnosis: str) -> str:
    """Диагноз одной строкой для человека: что случилось, почему и что сделать.

    Раньше человек видел только первую строку («🚫 ОТКАЗАНО В ДОСТУПЕ»), а причина и совет оставались в журнале.
    """
    lines = [line.strip() for line in str(diagnosis or "").splitlines() if line.strip()]
    if not lines:
        return ""

    def plain(line: str) -> str:
        return re.sub(r"^(?:[^\w«]+|Причина:|Решение:|\d+\.)+", "", line).strip().rstrip(".")

    title = plain(lines[0])
    title = title[:1] + title[1:].lower() if title.isupper() else title
    cause = next((plain(line) for line in lines[1:] if line.startswith("❌")), "")
    advice = next((plain(line) for line in lines[1:] if line.startswith(("Решение:", "1."))), "")
    if cause == "Причина не определена":
        cause = ""
    return ". ".join(part for part in (f"{title}: {cause}" if cause else title, advice) if part)


def diagnose_startup_error(error: Exception, exe_path: str = None, *, only_checking: bool = False) -> str:
    """
    Диагностирует ошибку запуска и возвращает понятное сообщение с решением.

    Args:
        error: Исключение которое произошло
        exe_path: Путь к exe файлу (опционально)
        only_checking: ошибка случилась при проверке или смене пресета. Рядом работает прежний движок, это нормально:
            его не ищем как помеху

    Returns:
        str: Понятное сообщение об ошибке с рекомендациями
    """

    error_str = str(error)
    error_code = getattr(error, 'winerror', None) or getattr(error, 'errno', None)

    # Определяем тип ошибки
    diagnostics = []

    # ========== Все профили выключил сам человек: права и антивирус ни при чём ==========
    if NO_ENABLED_PROFILES in error_str:
        return NO_ENABLED_PROFILES
    if PROGRAM_CLOSES in error_str:
        return PROGRAM_CLOSES

    # ========== Кончилось место на диске: перезагрузка не поможет (отчёт 22.0.1.152) ==========
    if getattr(error, "errno", None) == 28 or getattr(error, "winerror", None) in (39, 112):
        diagnostics.append("💾 НА ДИСКЕ КОНЧИЛОСЬ МЕСТО")
        diagnostics.append(f"Ответ Windows: {error_str}")
        diagnostics.append(f"❌ Причина: {_free_space_words(getattr(error, 'filename', None) or exe_path)}")
        diagnostics.append("   Решение: Освободите место на этом диске и запустите обход снова")
        return "\n".join(diagnostics)

    # ========== WinError 5: Отказано в доступе ==========
    if error_code == 5 or "WinError 5" in error_str or "отказано в доступе" in error_str.lower() or "access is denied" in error_str.lower():
        diagnostics.append("🚫 ОТКАЗАНО В ДОСТУПЕ")
        diagnostics.append(f"Ответ Windows: {error_str}")

        # Проверка 1: Права администратора
        try:
            from platforms import current as current_platform

            is_admin = current_platform().privileges.is_elevated()
            if not is_admin:
                diagnostics.append("❌ Причина: Программа запущена БЕЗ прав администратора")
                diagnostics.append("   Решение: Закройте программу и запустите от имени администратора")
                return "\n".join(diagnostics)
        except:
            hidden_error()

        # Проверка 2: конфликтующая программа помешала WinDivert
        try:
            from winws_runtime.health.launch_conflicts import build_launch_conflict_advice

            conflict_advice = build_launch_conflict_advice()
            if conflict_advice is not None:
                cause, solution = conflict_advice
                diagnostics.append(f"❌ Причина: {cause}")
                diagnostics.append(f"   Решение: {solution}")
                return "\n".join(diagnostics)
        except Exception:
            hidden_error()

        # Проверка 3: Антивирус блокирует
        av_blocking = _check_antivirus_blocking(exe_path)
        if av_blocking:
            diagnostics.append(f"❌ Причина: {av_blocking}")
            diagnostics.append("   Решение: Добавьте папку программы в исключения антивируса")
            return "\n".join(diagnostics)

        # Проверка 4: Предыдущий winws ещё работает. Стоит до проверки файла: запущенный exe Windows никому не даёт
        # открыть на запись, и «файл заблокирован неизвестным процессом» было бы неправдой (отчёт 22.0.1.122).
        # Останавливать его здесь нельзя: диагностика только называет причину.
        running_winws = None if only_checking else _check_winws_already_running()
        if running_winws:
            diagnostics.append(f"❌ Причина: Уже запущен процесс winws (PID: {running_winws})")
            diagnostics.append("   Решение: Остановите обход и запустите его снова")
            return "\n".join(diagnostics)

        # Проверка 5: Файл заблокирован другим процессом
        if exe_path and not only_checking and os.path.exists(exe_path):
            locked_by = _check_file_locked(exe_path)
            if locked_by:
                diagnostics.append(f"❌ Причина: Файл заблокирован процессом: {locked_by}")
                diagnostics.append("   Решение: Закройте указанный процесс или перезагрузите компьютер")
                return "\n".join(diagnostics)

        # Точную причину установить не удалось. Диагностика только называет
        # возможные причины: менять состояние системы «на всякий случай» —
        # не её дело.
        diagnostics.append("❌ Причина не определена")
        diagnostics.append("   Возможные решения:")
        diagnostics.append("   1. Добавьте папку программы в исключения антивируса")
        diagnostics.append("   2. Перезагрузите компьютер")
        return "\n".join(diagnostics)

    # ========== WinError 32: файл держит другая программа. Права тут ни при чём ==========
    if error_code == 32 or "WinError 32" in error_str:
        diagnostics.append("🔒 ФАЙЛ ЗАНЯТ ДРУГОЙ ПРОГРАММОЙ")
        diagnostics.append(f"Ответ Windows: {error_str}")
        name = _exe_name(exe_path)
        holders = _file_holders(exe_path)
        if holders:
            diagnostics.append(f"❌ Причина: {name} держит открытым {', '.join(holders)}")
            diagnostics.append("   Решение: Закройте эту программу и повторите")
        else:
            diagnostics.append(f"❌ Причина: {name} кто-то держит открытым, чаще всего его проверяет антивирус")
            diagnostics.append("   Решение: Повторите через минуту. Если не поможет, добавьте папку программы в исключения антивируса")
        return "\n".join(diagnostics)

    # ========== WinError 225 и 226: антивирус принял файл за вирус ==========
    if error_code in (225, 226) or "WinError 225" in error_str or "WinError 226" in error_str:
        antivirus = _antivirus_name()
        diagnostics.append(f"🛡 {_REFUSED_BY_ANTIVIRUS}")
        diagnostics.append(f"Ответ Windows: {error_str}")
        diagnostics.append(f"❌ Причина: {antivirus or 'Антивирус'} принимает {_exe_name(exe_path)} за вирус")
        diagnostics.append("   Решение: Добавьте папку программы в исключения антивируса и запустите обход снова")
        return "\n".join(diagnostics)

    # ========== WinError 2: Файл не найден ==========
    if error_code == 2 or "WinError 2" in error_str or "не удается найти" in error_str.lower() or "cannot find" in error_str.lower():
        diagnostics.append("📁 ФАЙЛ НЕ НАЙДЕН")
        diagnostics.append("")
        if exe_path:
            diagnostics.append(f"❌ Не найден файл: {exe_path}")
        diagnostics.append("   Решение: Переустановите программу или восстановите файлы")
        return "\n".join(diagnostics)

    # ========== WinError 740: Требуется повышение прав ==========
    if error_code == 740 or "WinError 740" in error_str:
        diagnostics.append("🔐 ТРЕБУЮТСЯ ПРАВА АДМИНИСТРАТОРА")
        diagnostics.append("")
        diagnostics.append("❌ Причина: Операция требует повышенных привилегий")
        diagnostics.append("   Решение: Запустите программу от имени администратора")
        return "\n".join(diagnostics)

    # ========== WinError 1314: Недостаточно привилегий ==========
    if error_code == 1314 or "WinError 1314" in error_str:
        diagnostics.append("🔐 НЕДОСТАТОЧНО ПРИВИЛЕГИЙ")
        diagnostics.append("")
        diagnostics.append("❌ Причина: У текущего пользователя нет необходимых прав")
        diagnostics.append("   Решение: Запустите программу от имени администратора")
        return "\n".join(diagnostics)

    # ========== WinError 1450: Недостаточно ресурсов ==========
    if error_code == 1450 or "WinError 1450" in error_str:
        diagnostics.append("💾 НЕДОСТАТОЧНО СИСТЕМНЫХ РЕСУРСОВ")
        diagnostics.append("")
        diagnostics.append("❌ Причина: Системе не хватает памяти или других ресурсов")
        diagnostics.append("   Решение: Закройте лишние программы и перезагрузите компьютер")
        return "\n".join(diagnostics)

    # ========== PermissionError ==========
    if isinstance(error, PermissionError):
        diagnostics.append("🚫 ОШИБКА ДОСТУПА")
        diagnostics.append("")
        diagnostics.append("❌ Причина: Нет прав на выполнение операции")
        diagnostics.append("   Решения:")
        diagnostics.append("   1. Запустите программу от имени администратора")
        diagnostics.append("   2. Проверьте антивирус на блокировки")
        return "\n".join(diagnostics)

    # ========== FileNotFoundError ==========
    if isinstance(error, FileNotFoundError):
        diagnostics.append("📁 ФАЙЛ ИЛИ ПАПКА НЕ НАЙДЕНЫ")
        diagnostics.append("")
        diagnostics.append(f"❌ {error_str}")
        diagnostics.append("   Решение: Переустановите программу")
        return "\n".join(diagnostics)

    # ========== Windows запретила файл (Smart App Control, политика организации) ==========
    if error_code == 4551:
        diagnostics.append("🛡 WINDOWS ЗАПРЕТИЛА ЗАПУСК ФАЙЛА")
        diagnostics.append("")
        diagnostics.append("❌ Причина: Включено «Интеллектуальное управление приложениями» Windows 11 или политика организации")
        diagnostics.append("   Решение: Откройте «Безопасность Windows» → «Управление приложениями и браузером» → "
                           "«Параметры интеллектуального управления приложениями» и выберите «Выкл.»")
        diagnostics.append(f"   Ответ Windows: {error_str}")
        return "\n".join(diagnostics)

    # ========== OSError с кодом ==========
    if isinstance(error, OSError) and error_code:
        diagnostics.append(f"⚠️ СИСТЕМНАЯ ОШИБКА (код {error_code})")
        diagnostics.append("")
        diagnostics.append(f"❌ {error_str}")
        diagnostics.append("   Решение: Перезагрузите компьютер и попробуйте снова")
        return "\n".join(diagnostics)

    # ========== Неизвестная ошибка ==========
    diagnostics.append("⚠️ ОШИБКА ЗАПУСКА")
    diagnostics.append("")
    diagnostics.append(f"❌ {error_str}")
    diagnostics.append("")
    diagnostics.append("   Попробуйте:")
    diagnostics.append("   1. Перезапустить программу от имени администратора")
    diagnostics.append("   2. Проверить антивирус")
    diagnostics.append("   3. Перезагрузить компьютер")

    return "\n".join(diagnostics)


def _free_space_words(path: object) -> str:
    """Сколько места осталось на диске программы: по этой строке отчёта видно и полный диск, и отказ по другой причине."""
    folder = os.path.dirname(os.path.abspath(str(path))) if path else os.getcwd()
    drive = os.path.splitdrive(folder)[0]
    try:
        free = f"свободно {shutil.disk_usage(folder).free / 1024 ** 2:.0f} МБ"
    except OSError:
        free = "места нет"
    return f"На диске {drive + ' ' if drive else ''}{free}, программе некуда записать файлы запуска"


def _exe_name(exe_path: str = None) -> str:
    return re.split(r"[\\/]", str(exe_path or ""))[-1] or f"{EXE_NAME_WINWS2} или {EXE_NAME_WINWS1}"


def _antivirus_name() -> str:
    try:
        return str(_detect_active_antivirus() or "")
    except Exception:
        hidden_error()
        return ""


def _file_holders(exe_path: str = None) -> list[str]:
    """Названия программ, которые держат файл (их знает Windows). Путь не пишем: в нём бывает имя пользователя.

    Сам движок не в счёт: запущенный exe тоже «открыт», но запустить его второй раз это не мешает."""
    if not exe_path:
        return []
    try:
        from zapret_update.processes import lock_holders

        engines = (EXE_NAME_WINWS1.lower(), EXE_NAME_WINWS2.lower())
        found = [text for text in lock_holders(exe_path) if not any(name in text.lower() for name in engines)]
        names = [re.sub(r" \([A-Za-z]:\\.*\)$", "", text).strip() for text in found]
        return [f"«{name}»" for name in dict.fromkeys(names) if name][:3]
    except Exception:
        hidden_error()
        return []


def _check_antivirus_blocking(exe_path: str = None) -> Optional[str]:
    """Проверяет, не блокирует ли антивирус файл"""
    try:
        exe_name = _exe_name(exe_path)
        antivirus_name = _detect_active_antivirus()
        if antivirus_name:
            normalized = str(antivirus_name or "").casefold()
            if "defender" in normalized or "microsoft" in normalized:
                return f"Windows Defender может блокировать {exe_name}"
            return f"Антивирус ({antivirus_name}) может блокировать {exe_name}"
    except Exception:
        hidden_error()

    return None


def _check_file_locked(file_path: str) -> Optional[str]:
    """Проверяет, заблокирован ли файл другим процессом"""
    try:
        fd = os.open(file_path, os.O_RDWR | os.O_EXCL)
        os.close(fd)
        return None
    except PermissionError:
        return "неизвестный процесс"
    except Exception:
        hidden_error()
        return None


def _check_winws_already_running() -> Optional[int]:
    """Проверяет, запущен ли уже winws"""
    try:
        from settings.mode import ALL_WINWS_EXE_NAMES

        for candidate in ALL_WINWS_EXE_NAMES:
            pid = _find_process_pid_by_name_winapi(candidate)
            if pid is not None:
                return pid
    except Exception:
        hidden_error()
    return None
