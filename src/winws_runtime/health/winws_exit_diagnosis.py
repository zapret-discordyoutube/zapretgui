# winws_runtime/health/winws_exit_diagnosis.py
"""Диагностика кодов завершения winws/winws2 (WinDivert exit-code diagnostics).

Handler-функции берут базовые тексты причин/решений из единой таблицы
``winws_runtime.health.windivert_diagnostics.WINDIVERT_ERROR_TABLE`` и
дополняют их динамическими probe-уточнениями (BFE, Secure Boot, файлы
драйвера, антивирус, сетевые адаптеры).
"""

import re
from dataclasses import dataclass
from typing import List, Optional, Tuple

from config.runtime_layout import APPLICATION_PATHS
from winws_runtime.health.antivirus_detection import (  # noqa: F401 (реэкспорт для фасада)
    _detect_active_antivirus,
    _find_known_antivirus_name,
    _is_windows_defender_active,
)
from winws_runtime.health.winws_output import (
    has_diagnostic_output,
    relevant_error_line,
)
from winws_runtime.health.windivert_diagnostics import (
    WINDIVERT_ERROR_TABLE,
    _ERROR_ACCESS_DENIED,
    _FWP_E_ALREADY_EXISTS,
    _FWP_E_IN_USE,
    _ERROR_BAD_PATHNAME,
    _ERROR_BAD_STUB_DATA,
    _ERROR_DRIVER_BLOCKED,
    _ERROR_DRIVER_FAILED_PRIOR_UNLOAD,
    _ERROR_FILE_NOT_FOUND,
    _ERROR_GEN_FAILURE,
    _ERROR_INVALID_IMAGE_HASH,
    _ERROR_INVALID_PARAMETER,
    _ERROR_NOT_ENOUGH_MEMORY,
    _ERROR_NOT_SAFEBOOT_SERVICE,
    _ERROR_NO_SUCH_DEVICE,
    _ERROR_VIRUS_DELETED,
    _ERROR_VIRUS_INFECTED,
    _ERROR_PATH_NOT_FOUND,
    _ERROR_PROCESS_ABORTED,
    _ERROR_SERVICE_DEPENDENCY_FAIL,
    _ERROR_SERVICE_DISABLED,
    _ERROR_SERVICE_DOES_NOT_EXIST,
    describe_windivert_conflict_hint,
    format_windows_error_code,
)
from utils.hidden_errors import hidden_error


@dataclass
class WinDivertDiagnosis:
    """Structured result of WinDivert error diagnosis."""
    cause: str                        # Human-readable cause
    solution: str                     # What the user should do
    auto_fix: Optional[str] = None   # Action ID: "enable_adapters", "enable_bfe", "cleanup_driver", None
    severity: str = "critical"        # "critical" | "warning"
    exit_code: int = 0                # Original exit code
    win32_error: Optional[int] = None # Mapped Win32 error (may differ from exit_code)
    # True, когда win32_error не измерен, а восстановлен эвристикой из
    # усечённого кода завершения (34 → 1058). Такой код и построенная на нём
    # причина обязаны показываться пользователю как предположение.
    win32_error_inferred: bool = False
    # False, когда известен сам тип сбоя, но исходный Win32-код уже потерян
    # внутри winws2. В таком случае нельзя писать пользователю «Найдена причина».
    cause_is_exact: bool = True


def format_winws_exit_diagnosis(
    diagnosis: WinDivertDiagnosis,
    *,
    exe_name: str = "winws",
) -> str:
    """Собирает подробную, но понятную ошибку для верхнего InfoBar.

    Код завершения процесса Windows иногда обрезает до одного байта: например,
    WinDivert возвращает 1058, а ``winws2.exe`` завершается с кодом 34. Поэтому
    пользователю важно показать оба значения и не подменять причину первой
    служебной строкой вывода ``winws``.

    Измеренное и предположенное разделены: если Win32-код не получен от
    процесса, а восстановлен эвристикой (``win32_error_inferred``), он
    показывается как предположение и стоит после фактического кода завершения,
    а причина подаётся как вероятная, а не как установленная.
    """
    executable = str(exe_name or "winws").strip() or "winws"
    cause = str(getattr(diagnosis, "cause", "") or "").strip().rstrip(".")
    solution = str(getattr(diagnosis, "solution", "") or "").strip().rstrip(".")
    inferred = bool(getattr(diagnosis, "win32_error_inferred", False))
    cause_is_exact = bool(getattr(diagnosis, "cause_is_exact", True))

    try:
        exit_code = int(getattr(diagnosis, "exit_code", 0))
    except (TypeError, ValueError):
        exit_code = 0
    try:
        raw_win32_error = getattr(diagnosis, "win32_error", None)
        win32_error = int(raw_win32_error) if raw_win32_error is not None else None
    except (TypeError, ValueError):
        win32_error = None

    code_parts: list[str] = []
    if win32_error is not None:
        win32_text = format_windows_error_code(win32_error)
        if exit_code and exit_code != win32_error:
            exit_text = format_windows_error_code(exit_code)
            if inferred:
                # Измеренный факт первым, восстановленный код — как догадка.
                code_parts.append(f"код завершения процесса {exit_text}")
                code_parts.append(f"предположительно код ошибки Windows {win32_text}")
            else:
                code_parts.append(f"код ошибки Windows {win32_text}")
                code_parts.append(f"код завершения процесса {exit_text}")
        else:
            code_parts.append(f"код ошибки {win32_text}")
    elif exit_code:
        code_parts.append(f"код завершения процесса {format_windows_error_code(exit_code)}")

    message = f"{executable} не запустился"
    if cause:
        if not cause_is_exact:
            cause_label = "Что известно"
        else:
            cause_label = "Вероятная причина" if inferred else "Найдена причина"
        message = f"{message}. {cause_label}: {cause}"
    if code_parts:
        message = f"{message} ({'; '.join(code_parts)})"
    if solution:
        message = f"{message}. Что сделать: {solution}"

    auto_fix = str(getattr(diagnosis, "auto_fix", "") or "").strip()
    if auto_fix:
        message = f"[AUTOFIX:{auto_fix}]{message}"
    return message


def _diagnosis_from_table(code: int, *, severity: str = "critical") -> WinDivertDiagnosis:
    """Базовый диагноз из единой таблицы кодов (без динамических уточнений)."""
    record = WINDIVERT_ERROR_TABLE[code]
    return WinDivertDiagnosis(
        cause=record.cause,
        solution=record.solution,
        auto_fix=record.auto_fix_action,
        severity=severity,
    )


# stderr patterns → Win32 error mapping (for when exit code is truncated)
_STDERR_TO_WIN32: List[Tuple[str, int]] = [
    ("the service cannot be started", _ERROR_SERVICE_DISABLED),
    ("service is disabled", _ERROR_SERVICE_DISABLED),
    ("no enabled devices", _ERROR_SERVICE_DISABLED),
    ("access is denied", _ERROR_ACCESS_DENIED),
    ("access denied", _ERROR_ACCESS_DENIED),
    ("hash for file is not valid", _ERROR_INVALID_IMAGE_HASH),
    ("invalid image hash", _ERROR_INVALID_IMAGE_HASH),
    ("disable secure boot", _ERROR_INVALID_IMAGE_HASH),
    ("contains a virus or potentially unwanted software", _ERROR_VIRUS_DELETED),
    ("driver blocked", _ERROR_DRIVER_BLOCKED),
    ("blocked from loading", _ERROR_DRIVER_BLOCKED),
    ("driver failed prior unload", _ERROR_DRIVER_FAILED_PRIOR_UNLOAD),
    # Остатки фильтров WFP от прошлого запуска. Сборка winws на Cygwin отдаёт
    # кодом завершения только младший байт (9 и 10), поэтому опознаём по тексту.
    ("guid or luid already exists", _FWP_E_ALREADY_EXISTS),
    ("object with that guid", _FWP_E_ALREADY_EXISTS),
    ("referenced by other objects", _FWP_E_IN_USE),
    ("bad pathname", _ERROR_BAD_PATHNAME),
    ("service does not exist", _ERROR_SERVICE_DOES_NOT_EXIST),
    ("dependency service", _ERROR_SERVICE_DEPENDENCY_FAIL),
    ("process terminated unexpectedly", _ERROR_PROCESS_ABORTED),
    ("not enough memory", _ERROR_NOT_ENOUGH_MEMORY),
    ("insufficient resources", _ERROR_NOT_ENOUGH_MEMORY),
    ("parameter is incorrect", _ERROR_INVALID_PARAMETER),
    ("a device attached to the system is not functioning", _ERROR_GEN_FAILURE),
]


# отчёт 22.0.1.124: файлы открывались при проверке пресета, а после сброса прав — уже нет, и движок падал с кодом 0xE24C4A02
_LUA_FILE_RE = re.compile(r"(?:could not (?:open|unzip) lua file|LUA file) '([^']+)'", re.IGNORECASE)


def diagnose_winws_exit(exit_code: int, stderr: str = "") -> Optional[WinDivertDiagnosis]:
    """Diagnose winws2 exit code + stderr and return structured result.

    The exit code of winws2 equals the raw Win32 GetLastError() value after
    WinDivertOpen() fails.  However, the exit code may be truncated to 8 bits
    in some scenarios (e.g. 1058 → 34).  Therefore stderr text is parsed first
    as the primary signal, and exit_code is used as fallback.

    Returns None if exit_code is 0 (success) or diagnosis is not applicable.
    """
    if exit_code == 0:
        return None

    stderr_lower = (stderr or "").lower()

    # В zapret2 v1.0.3 и в текущем upstream после неудачного
    # GetOverlappedResult() не сохраняется новый GetLastError(). В результате
    # остаётся предыдущее штатное ERROR_IO_PENDING (997), а Cygwin-процесс
    # завершает работу усечённым кодом 229. Это не ERROR_PIPE_LOCAL и не
    # самостоятельная причина WinDivert — исходный Win32-код уже утрачен.
    if (
        int(exit_code) == 229
        and "windivert: recv failed" in stderr_lower
        and "errno 5" in stderr_lower
    ):
        return WinDivertDiagnosis(
            cause=(
                "winws2 сообщил «windivert: recv failed. errno 5»: "
                "асинхронное чтение пакетов из WinDivert завершилось ошибкой, "
                "но winws2 потерял исходный код Windows. Код 229 — усечённый "
                "остаток штатного ERROR_IO_PENDING (997), а не причина сбоя WinDivert"
            ),
            solution=(
                "Закройте другие программы, использующие WinDivert, и повторите запуск. "
                "Если активен только один winws2, перезагрузите Windows. "
                "Полный вывод winws2 сохранён в журнале программы"
            ),
            severity="critical",
            exit_code=int(exit_code),
            win32_error=None,
            cause_is_exact=False,
        )

    lua_file = _LUA_FILE_RE.search(stderr or "")
    if lua_file:
        return WinDivertDiagnosis(
            cause=f"Движок не смог прочитать файл «{lua_file.group(1)}»",
            solution=(
                "Перед чтением этих файлов движок отдаёт лишние права, поэтому обычно мешают права папки программы или антивирус. "
                "Добавьте папку Zapret в исключения антивируса. Если не помогло, установите программу в папку C:\\Zapret"
            ),
            severity="critical",
            exit_code=int(exit_code),
            win32_error=None,
        )

    # 1. Resolve the real Win32 error from stderr text (more reliable)
    win32_error = exit_code
    win32_error_inferred = False
    for pattern, code in _STDERR_TO_WIN32:
        if pattern in stderr_lower:
            win32_error = code
            break

    # Winws2 can return the raw Win32 error truncated to one byte.
    # ERROR_SERVICE_DISABLED 1058 becomes process exit code 34, often without
    # stderr in GUI launch mode. Treat that as the same driver-service failure.
    # "Без stderr" здесь означает "без диагностики": служебный баннер версии
    # winws2 печатает всегда, и раньше он один ломал эту ветку.
    # Это единственная ветка, где Win32-код не измерен, а угадан, поэтому она
    # помечает диагноз как предположительный.
    if win32_error == 34 and not has_diagnostic_output(stderr):
        win32_error = _ERROR_SERVICE_DISABLED
        win32_error_inferred = True

    # 2. Dispatch to specific handlers
    handler = _EXIT_CODE_HANDLERS.get(win32_error)
    # 2 и 3 — слишком общие коды: о драйвере они говорят, только если winws сам назвал WinDivert
    if win32_error in (_ERROR_FILE_NOT_FOUND, _ERROR_PATH_NOT_FOUND) and "error opening filter" in stderr_lower:
        handler = _handle_driver_file_not_found
    if handler:
        diag = handler(exit_code, stderr)
        diag.exit_code = exit_code
        diag.win32_error = win32_error
        diag.win32_error_inferred = win32_error_inferred
        return diag

    # 3. Fallback: generic WinDivert error
    # «windivert:» с двоеточием — так движок начинает свои ошибки; само слово есть и в путях к файлам фильтров
    if "windivert:" in stderr_lower or "error opening filter" in stderr_lower:
        first_line = _extract_relevant_error_line(stderr)[:200]
        return WinDivertDiagnosis(
            cause=f"Ошибка WinDivert (код {format_windows_error_code(exit_code)})",
            solution=first_line or "Перезагрузите компьютер и попробуйте снова",
            severity="critical",
            exit_code=exit_code,
            win32_error=win32_error,
            win32_error_inferred=win32_error_inferred,
        )

    return None


def _extract_relevant_error_line(stderr: str) -> str:
    """Самая содержательная строка вывода (см. winws_output — единый разбор)."""
    return relevant_error_line(stderr, fallback="first")


# ---------------------------------------------------------------------------
#  Per-error-code handlers
# ---------------------------------------------------------------------------

def _handle_service_disabled(exit_code: int, stderr: str) -> WinDivertDiagnosis:
    """ERROR_SERVICE_DISABLED (1058) — the most common WinDivert error."""
    # Run sub-checks to narrow down the cause
    cause, solution, auto_fix = _probe_service_disabled_cause()
    return WinDivertDiagnosis(
        cause=cause, solution=solution, auto_fix=auto_fix, severity="critical",
    )


def _handle_invalid_image_hash(exit_code: int, stderr: str) -> WinDivertDiagnosis:
    secure_boot = _check_secure_boot()
    if secure_boot:
        return WinDivertDiagnosis(
            cause="Secure Boot блокирует загрузку драйвера WinDivert",
            solution="Отключите Secure Boot в BIOS/UEFI настройках",
            severity="critical",
        )
    return _diagnosis_from_table(_ERROR_INVALID_IMAGE_HASH)


def _handle_access_denied(exit_code: int, stderr: str) -> WinDivertDiagnosis:
    try:
        from platforms import current as current_platform

        if not current_platform().privileges.is_elevated():
            return WinDivertDiagnosis(
                cause="Программа запущена без прав администратора",
                solution="Запустите программу от имени администратора",
                severity="critical",
            )
    except Exception:
        hidden_error()
    try:
        from winws_runtime.health.launch_conflicts import build_launch_conflict_advice

        conflict_advice = build_launch_conflict_advice()
        if conflict_advice is not None:
            cause, solution = conflict_advice
            return WinDivertDiagnosis(
                cause=cause,
                solution=solution,
                severity="critical",
            )
    except Exception:
        hidden_error()
    return _diagnosis_from_table(_ERROR_ACCESS_DENIED)


def windows_on_arm() -> bool:
    """The computer itself is ARM64, whatever this program was built for."""
    from platforms.windows.machine_facts import is_arm64

    return is_arm64()


def _handle_driver_blocked(exit_code: int, stderr: str) -> WinDivertDiagnosis:
    """1275: служба драйвера от другой копии программы — убирается сама (повтор запуска); иначе Windows не пускает
    драйвер списком блокировки — кнопка «Исправить» (см. windivert_auto_fix)."""
    diagnosis = _diagnosis_from_table(_ERROR_DRIVER_BLOCKED)
    if windows_on_arm():
        # no signed ARM64 build of the WinDivert driver exists (owner 2026-12-19: say so honestly, no test mode offer)
        diagnosis.cause = "Компьютер на процессоре ARM: для него нет подписанного драйвера обхода (WinDivert)"
        diagnosis.solution = (
            "Zapret работает только на компьютерах с процессором Intel или AMD (x86/x64). Драйвер WinDivert для ARM "
            "пока никто не подписал, а неподписанный Windows не загружает. Обойти блокировки на этом компьютере "
            "можно через VPN или прокси, например модуль Telegram Proxy этой программы для Telegram"
        )
        diagnosis.auto_fix = None
        return diagnosis
    try:
        from winws_runtime.health.windivert_auto_fix import foreign_own_driver_service

        foreign = foreign_own_driver_service()
    except Exception:
        hidden_error()
        foreign = ""
    if foreign:
        diagnosis.cause = f"Служба драйвера осталась от другой копии программы и указывает на чужой файл: {foreign}"
        diagnosis.solution = "Программа уберёт эту службу и запустит обход снова"
        diagnosis.auto_fix = "reset_driver_service"
    return diagnosis


def _handle_driver_file_not_found(exit_code: int, stderr: str) -> WinDivertDiagnosis:
    """2 / 3: Windows не нашла файл драйвера, когда загружала службу (воспроизведено на Windows 10, 2026-12-22).

    Причины по порядку проверки: файла нет в папке программы; служба осталась от другой копии и указывает на чужой
    файл; файл на месте, но Windows его не отдают — так ведут себя антивирусы, это предположение, а не факт."""
    root = str(APPLICATION_PATHS.root)
    antivirus = _detect_active_antivirus() or ""
    exclusions = f"исключения антивируса{f' {antivirus}' if antivirus else ''}"
    missing = _check_windivert_files()
    if missing:
        return WinDivertDiagnosis(
            cause=f"В папке программы нет файла: {', '.join(missing)}. Чаще всего его забирает в карантин антивирус",
            solution=f"Добавьте папку {root} в {exclusions}, верните файл из карантина или переустановите программу",
        )
    try:
        from winws_runtime.health.windivert_auto_fix import foreign_own_driver_service

        foreign = foreign_own_driver_service()
    except Exception:
        hidden_error()
        foreign = ""
    if foreign:
        return WinDivertDiagnosis(
            cause=f"Служба драйвера осталась от другой копии программы и указывает на чужой файл: {foreign}",
            solution="Программа уберёт эту службу и запустит обход снова. Если не поможет — перезагрузите компьютер",
            auto_fix="reset_driver_service",
        )
    return WinDivertDiagnosis(
        cause=(
            "Файл драйвера Monkey64.sys лежит на месте, но Windows не смогла его загрузить и отвечает «файл не найден». "
            + (f"Возможно, его блокирует антивирус {antivirus}" if antivirus else "Возможно, его блокирует антивирус")
        ),
        solution=f"Добавьте папку {root} в {exclusions}, перезагрузите компьютер и запустите Zapret снова",
        cause_is_exact=False,
    )


def _handle_driver_prior_unload(exit_code: int, stderr: str) -> WinDivertDiagnosis:
    return _diagnosis_from_table(_ERROR_DRIVER_FAILED_PRIOR_UNLOAD)


def _handle_service_not_exist(exit_code: int, stderr: str) -> WinDivertDiagnosis:
    # Check if WinDivert files exist
    missing = _check_windivert_files()
    if missing:
        return WinDivertDiagnosis(
            cause=f"Отсутствуют файлы WinDivert: {', '.join(missing)}",
            solution="Переустановите программу или восстановите файлы из архива",
            severity="critical",
        )
    return _diagnosis_from_table(_ERROR_SERVICE_DOES_NOT_EXIST)


def _handle_dependency_fail(exit_code: int, stderr: str) -> WinDivertDiagnosis:
    bfe_ok = _check_bfe_service()
    if not bfe_ok:
        return WinDivertDiagnosis(
            cause="Служба Base Filtering Engine (BFE) не запущена",
            solution="Включите BFE: sc config BFE start= auto && net start BFE",
            auto_fix="enable_bfe",
            severity="critical",
        )
    return _diagnosis_from_table(_ERROR_SERVICE_DEPENDENCY_FAIL)


def _handle_not_enough_memory(exit_code: int, stderr: str) -> WinDivertDiagnosis:
    return _diagnosis_from_table(_ERROR_NOT_ENOUGH_MEMORY, severity="warning")


def _handle_gen_failure(exit_code: int, stderr: str) -> WinDivertDiagnosis:
    adapters_ok = _check_network_adapters()
    if not adapters_ok:
        return WinDivertDiagnosis(
            cause="Все сетевые адаптеры отключены",
            solution="Включите хотя бы один сетевой адаптер",
            auto_fix="enable_adapters",
            severity="critical",
        )
    return _diagnosis_from_table(_ERROR_GEN_FAILURE)


def _handle_invalid_parameter(exit_code: int, stderr: str) -> WinDivertDiagnosis:
    import re
    stderr_lower = (stderr or "").lower()

    if "incompatible nfqws2_compat_ver" in stderr_lower:
        return WinDivertDiagnosis(
            cause="winws2.exe и Lua-скрипты от разных версий",
            solution="Обновите папку lua вместе с winws2.exe или переустановите программу",
            severity="critical",
        )

    if "windivert" in stderr_lower and "error opening filter" in stderr_lower:
        if "the service cannot be started" in stderr_lower or "service is disabled" in stderr_lower:
            return _handle_service_disabled(exit_code, stderr)
        return WinDivertDiagnosis(
            cause="WinDivert не смог открыть фильтр",
            solution=_extract_relevant_error_line(stderr) or "Проверьте состояние драйвера WinDivert",
            severity="critical",
        )

    m = re.search(r"desync function '([^']+)' does not exist", stderr or "")
    if m:
        return _diagnose_missing_lua_function(m.group(1))

    # Lua script syntax/runtime error
    if "lua" in stderr_lower and ("error" in stderr_lower or "syntax" in stderr_lower):
        return WinDivertDiagnosis(
            cause="Ошибка в Lua-скрипте",
            solution="Переустановите программу или проверьте файлы в папке lua/",
            severity="critical",
        )

    return _diagnosis_from_table(_ERROR_INVALID_PARAMETER, severity="warning")


def _diagnose_missing_lua_function(func_name: str) -> WinDivertDiagnosis:
    """winws2: «desync function 'X' does not exist» — функции X нет в загруженных lua.

    Отсутствующий на диске lua-файл winws2 сообщает раньше и другим текстом
    (LUA file ... not accessible), поэтому здесь две причины: функция из
    известного файла, который пресет не подключил, или опечатка в имени.
    Справочник функций — profile.winws2_language.lua_catalog, тот же, по
    которому редактор пресета подчёркивает такую строку.
    """
    from profile.winws2_language.lua_catalog import LUA_FUNCTIONS_BY_NAME, closest_lua_function_names

    spec = LUA_FUNCTIONS_BY_NAME.get(func_name)
    if spec is not None:
        lua_init = f"--lua-init=@lua/{spec.files[0]}"
        return WinDivertDiagnosis(
            cause=f"Lua-функция «{func_name}» есть в файле lua/{spec.files[0]}, но пресет этот файл не подключает",
            solution=(
                f"Добавьте в начало пресета строку {lua_init} — в редакторе пресета это сделает Ctrl+. "
                "на подчёркнутой строке. Если такая строка уже есть, файл повреждён: переустановите программу"
            ),
            severity="critical",
        )
    suggestions = closest_lua_function_names(func_name)
    if suggestions:
        return WinDivertDiagnosis(
            cause=(
                f"В пресете опечатка: Lua-функции «{func_name}» не существует. "
                f"Возможно, имелось в виду «{suggestions[0]}»"
            ),
            solution=(
                f"Исправьте в строке --lua-desync имя «{func_name}» на «{suggestions[0]}» — "
                "в редакторе пресета строка подчёркнута, Ctrl+. исправит её"
            ),
            severity="critical",
        )
    return WinDivertDiagnosis(
        cause=f"Lua-функции «{func_name}» нет ни в одном lua-файле программы",
        solution=(
            "Проверьте имя функции в строке --lua-desync или подключите свой lua-файл "
            "с этой функцией через --lua-init"
        ),
        severity="critical",
    )


def _handle_bad_pathname(exit_code: int, stderr: str) -> WinDivertDiagnosis:
    missing = _check_windivert_files()
    diagnosis = _diagnosis_from_table(_ERROR_BAD_PATHNAME)
    if missing:
        diagnosis.cause += f": {', '.join(missing)}"
    return diagnosis


def _handle_process_aborted(exit_code: int, stderr: str) -> WinDivertDiagnosis:
    return _diagnosis_from_table(_ERROR_PROCESS_ABORTED)


def _diagnose_wfp_leftovers(code: int) -> WinDivertDiagnosis:
    """Windows отказалась ставить фильтры обхода.

    Базовый текст общий; если найден другой обход или работает защита игры, подсказка называет их по имени. Защита игры —
    предположение, а не доказанная причина, поэтому «возможно».
    """
    diagnosis = _diagnosis_from_table(code)
    hint = describe_windivert_conflict_hint()
    if hint:
        diagnosis.solution = f"{hint}. {diagnosis.solution}"
        return diagnosis
    from winws_runtime.health.game_protection import refusing_protection, running_game_protection

    refusing = refusing_protection() if code == _FWP_E_IN_USE else ""
    if refusing:
        diagnosis.solution = (
            f"Открыта игра с защитой {refusing}: пока она работает, Windows не принимает новые фильтры. "
            "Закройте игру — обход включится сам. Чтобы играть с обходом, включайте Zapret до запуска игры"
        )
        return diagnosis
    protection = running_game_protection()
    if protection:
        diagnosis.solution = (
            f"Сейчас работает защита игр от читов ({', '.join(protection)}) — возможно, мешает она. {diagnosis.solution}"
        )
    return diagnosis


def _handle_no_such_device(exit_code: int, stderr: str) -> WinDivertDiagnosis:
    """433: драйвер останавливают, пока им кто-то пользуется (отчёт 2026-12-22: рядом работал чужой winws.exe)."""
    diagnosis = _diagnosis_from_table(_ERROR_NO_SUCH_DEVICE)
    hint = describe_windivert_conflict_hint()
    if hint:
        diagnosis.solution = f"{hint}. {diagnosis.solution}"
    return diagnosis


def _handle_fwp_already_exists(exit_code: int, stderr: str) -> WinDivertDiagnosis:
    return _diagnose_wfp_leftovers(_FWP_E_ALREADY_EXISTS)


def _handle_fwp_in_use(exit_code: int, stderr: str) -> WinDivertDiagnosis:
    return _diagnose_wfp_leftovers(_FWP_E_IN_USE)


# Handler dispatch table
_EXIT_CODE_HANDLERS = {
    _ERROR_SERVICE_DISABLED: _handle_service_disabled,
    _ERROR_INVALID_IMAGE_HASH: _handle_invalid_image_hash,
    _ERROR_ACCESS_DENIED: _handle_access_denied,
    _ERROR_DRIVER_BLOCKED: _handle_driver_blocked,
    _ERROR_DRIVER_FAILED_PRIOR_UNLOAD: _handle_driver_prior_unload,
    _ERROR_SERVICE_DOES_NOT_EXIST: _handle_service_not_exist,
    _ERROR_SERVICE_DEPENDENCY_FAIL: _handle_dependency_fail,
    _ERROR_NOT_ENOUGH_MEMORY: _handle_not_enough_memory,
    _ERROR_GEN_FAILURE: _handle_gen_failure,
    _ERROR_INVALID_PARAMETER: _handle_invalid_parameter,
    _ERROR_BAD_PATHNAME: _handle_bad_pathname,
    _ERROR_PROCESS_ABORTED: _handle_process_aborted,
    _ERROR_NO_SUCH_DEVICE: _handle_no_such_device,
    _ERROR_VIRUS_INFECTED: lambda exit_code, stderr: _diagnosis_from_table(_ERROR_VIRUS_INFECTED),
    _ERROR_VIRUS_DELETED: lambda exit_code, stderr: _diagnosis_from_table(_ERROR_VIRUS_DELETED),
    _ERROR_NOT_SAFEBOOT_SERVICE: lambda exit_code, stderr: _diagnosis_from_table(_ERROR_NOT_SAFEBOOT_SERVICE),
    _ERROR_BAD_STUB_DATA: lambda exit_code, stderr: _diagnosis_from_table(_ERROR_BAD_STUB_DATA),
    _FWP_E_ALREADY_EXISTS: _handle_fwp_already_exists,
    _FWP_E_IN_USE: _handle_fwp_in_use,
}


# ---------------------------------------------------------------------------
#  System probe helpers
# ---------------------------------------------------------------------------

def _probe_service_disabled_cause() -> Tuple[str, str, Optional[str]]:
    """Narrow down why 'service cannot be started' (1058).

    Returns (cause, solution, auto_fix_action).
    """
    # Check 1: WinDivert files missing (AV quarantine)
    missing = _check_windivert_files()
    if missing:
        return (
            f"Файлы WinDivert отсутствуют (возможно удалены антивирусом): {', '.join(missing)}",
            "Добавьте папку программы в исключения антивируса и переустановите",
            None,
        )

    # Check 2: BFE service
    if not _check_bfe_service():
        return (
            "Служба Base Filtering Engine (BFE) отключена — WinDivert зависит от неё",
            "Включите BFE: sc config BFE start= auto && net start BFE",
            "enable_bfe",
        )

    # Check 3: запись службы драйвера застряла после остановки
    stuck_driver = _find_stuck_windivert_driver_service()
    if stuck_driver:
        return (
            f"Запись службы драйвера WinDivert ({stuck_driver}) осталась после остановки: "
            "её держит открытой другая программа",
            "Закройте окно «Службы», Process Hacker, Process Explorer и другие программы "
            "обхода блокировок и повторите запуск; если не поможет — перезагрузите компьютер",
            None,
        )

    # Check 4: Kaspersky after a real WinDivert start failure.
    try:
        from winws_runtime.health.launch_conflicts import build_launch_conflict_advice

        conflict_advice = build_launch_conflict_advice()
        if conflict_advice is not None:
            cause, solution = conflict_advice
            return cause, solution, None
    except Exception:
        hidden_error()

    # Check 5: Antivirus
    av = _detect_active_antivirus()
    if av:
        return (
            f"Антивирус ({av}) может блокировать загрузку драйвера WinDivert",
            "Добавьте папку программы в исключения антивируса",
            None,
        )

    # Check 6: Network adapters. This check must be late because Win32 1058
    # is a generic service-disabled error and otherwise easily turns into a
    # ложный диагноз про адаптеры.
    if not _check_network_adapters():
        return (
            "Не найден ни один активный сетевой адаптер — WinDivert не к чему привязаться",
            "Включите хотя бы один сетевой адаптер в системе и повторите запуск",
            "enable_adapters",
        )

    # Check 7: драйвер зарегистрирован, но фильтр открыть нельзя.
    #
    # Проверка стоит последней намеренно. Probe выполняется уже после смерти
    # winws2 и с флагом NO_INSTALL, а WinDivert по умолчанию снимает свою
    # службу при закрытии последнего дескриптора. Поэтому "службы нет"
    # (ERROR_SERVICE_DOES_NOT_EXIST) — это обычное состояние покоя, а не
    # причина отказа: раньше эта ветка стояла четвёртой, срабатывала почти на
    # каждом падении 34/1058 и глушила проверки Kaspersky/антивируса/адаптеров.
    # Диагностическую ценность имеет только обратный случай: служба есть, а
    # NETWORK layer всё равно не открывается.
    try:
        from winws_runtime.runtime.system_ops import probe_windivert_state_runtime

        probe = probe_windivert_state_runtime()
        if probe.installed and not probe.ready:
            probe_code_suffix = (
                f" (код {int(probe.error_code)})" if probe.error_code is not None else ""
            )
            return (
                f"WinDivert ещё не готов после предыдущего запуска или очистки{probe_code_suffix}",
                "Подождите пару секунд и попробуйте снова. Если повторяется — перезапустите программу или ПК",
                None,
            )
    except Exception:
        hidden_error()

    # Fallback: базовый текст 1058 из единой таблицы.
    record = WINDIVERT_ERROR_TABLE[_ERROR_SERVICE_DISABLED]
    return (record.cause, record.solution, record.auto_fix_action)


def _check_network_adapters() -> bool:
    """Return True if at least one network adapter is enabled/up."""
    try:
        from dns.system_dns import list_interfaces

        return any(interface.connected for interface in list_interfaces())
    except Exception:
        hidden_error()
        return True  # assume OK on failure


def _check_windivert_files() -> List[str]:
    """Return list of missing critical WinDivert files."""
    import os

    # В поставке ZapretGUI драйвер обычно переименован в Monkey64.sys. Старое
    # имя WinDivert64.sys тоже поддерживаем, но наличие обоих файлов сразу не
    # требуется. Раньше здесь импортировалась несуществующая константа
    # WINDIVERT_FOLDER, из-за чего проверка целиком и незаметно пропускалась.
    required_groups = (
        ("WinDivert.dll", ("WinDivert.dll",)),
        (
            "драйвер WinDivert (Monkey64.sys или WinDivert64.sys)",
            ("Monkey64.sys", "WinDivert64.sys"),
        ),
    )
    missing: List[str] = []
    for label, candidates in required_groups:
        if not any(os.path.isfile(APPLICATION_PATHS.exe_dir / name) for name in candidates):
            missing.append(label)
    return missing


def _check_bfe_service() -> bool:
    """Return True if Base Filtering Engine service is running."""
    try:
        from platforms import current as current_platform

        return bool(current_platform().services.is_running("BFE"))
    except Exception:
        hidden_error()
        return True  # assume OK


def _check_secure_boot() -> bool:
    """Return True if Secure Boot is ENABLED (via registry)."""
    from platforms.windows.machine_facts import secure_boot_enabled

    return secure_boot_enabled()


def _find_stuck_windivert_driver_service() -> Optional[str]:
    """Имя службы драйвера, запись которой застряла после остановки.

    Застрявшая запись — «остановлена и отключена»: драйвер уже выгружен, а
    запись, помеченная на удаление, осталась, потому что её хэндл держит
    какая-то программа. Запустить такую службу нельзя (ошибка 1058).

    Одного «отключена» для такого вывода мало: у РАБОТАЮЩЕГО драйвера запись
    тоже «отключена и помечена на удаление» — так его помечает сама
    библиотека WinDivert сразу после запуска.
    """
    try:
        from winws_runtime.engine import winapi
        from winws_runtime.engine.driver import DRIVER_SERVICE_NAMES

        for service_name in DRIVER_SERVICE_NAMES:
            info = winapi.query_service(service_name)
            if info is None:
                continue
            if info.state == winapi.SERVICE_STOPPED and info.start_type == winapi.SERVICE_DISABLED:
                return service_name
        return None
    except Exception:
        hidden_error()
        return None
