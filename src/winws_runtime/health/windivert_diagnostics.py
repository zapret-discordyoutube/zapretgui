# winws_runtime/health/windivert_diagnostics.py
"""Единый центр диагностики WinDivert.

Здесь живут:
- канонические определения Win32-кодов ошибок WinDivert (единственная точка
  определения числовых литералов, остальные модули импортируют имена);
- декларативная таблица код → (причина, решение, auto_fix action);
- ``describe_windivert_error`` — пользовательский текст с номером кода;
- проверка службы драйвера перед запуском с подсказкой о конфликте WinDivert.

Модуль намеренно не импортирует ``winws_runtime.runtime.system_ops`` на
уровне модуля: system_ops сам импортирует отсюда канонический код 1072,
поэтому все обращения к runtime-функциям выполняются лениво.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional
from utils.hidden_errors import hidden_error



# --- Канонические Win32-коды ошибок WinDivert (единственная точка определения) ---
# Windows не нашла файл драйвера (2) или его папку (3), когда загружала службу драйвера.
_ERROR_FILE_NOT_FOUND = 2
_ERROR_PATH_NOT_FOUND = 3
_ERROR_ACCESS_DENIED = 5
_ERROR_NOT_ENOUGH_MEMORY = 8
_ERROR_GEN_FAILURE = 31
_ERROR_INVALID_PARAMETER = 87
_ERROR_BAD_PATHNAME = 161
# ERROR_NO_SUCH_DEVICE: сетевой стек/WFP ещё переинициализируется — типично
# сразу после переключения сети или выхода из сна.
_ERROR_NO_SUCH_DEVICE = 433
# Антивирус счёл драйвер угрозой: файл не открывается (225) или уже удалён (226).
_ERROR_VIRUS_INFECTED = 225
_ERROR_VIRUS_DELETED = 226
_ERROR_INVALID_IMAGE_HASH = 577
_ERROR_DRIVER_FAILED_PRIOR_UNLOAD = 654
_ERROR_SERVICE_DISABLED = 1058
_ERROR_SERVICE_DOES_NOT_EXIST = 1060
_ERROR_PROCESS_ABORTED = 1067
_ERROR_SERVICE_DEPENDENCY_FAIL = 1068
_ERROR_SERVICE_MARKED_FOR_DELETE = 1072
_ERROR_NOT_SAFEBOOT_SERVICE = 1084
_ERROR_DRIVER_BLOCKED = 1275
# EPT_S_NOT_REGISTERED: плавающая гонка SCM сразу после stop/cleanup.
_ERROR_EPT_S_NOT_REGISTERED = 1753
# RPC_X_BAD_STUB_DATA: просьба создать службу драйвера дошла до Windows испорченной. Отчёты 26.12.2026: у обоих людей
# стоит 360 Total Security, службы драйвера в системе так и не появилось.
_ERROR_BAD_STUB_DATA = 1783
# Коды платформы фильтрации Windows (WFP), значения — из winerror.h.
# Каждый winws открывает в WFP свой сеанс и ставит в нём фильтры; Windows может
# отказать. Ожидание не лечит: по отчётам 2026-12-22 отказ 0x8032000A остаётся
# и после паузы, и после полной выгрузки нашего драйвера, а встречается чаще у
# людей с играми под защитой в ядре (см. game_protection). Коды отказа:
# - FWP_E_ALREADY_EXISTS: "An object with that GUID or LUID already exists";
# - FWP_E_IN_USE: "The object is referenced by other objects so cannot be deleted".
# Сборка winws на Cygwin отдаёт кодом завершения только младший байт: 9 и 10.
_FWP_E_ALREADY_EXISTS = 0x80320009
_FWP_E_IN_USE = 0x8032000A

_WFP_LEFTOVERS_SOLUTION = (
    "Закройте игры с защитой от читов и другие программы обхода блокировок (GoodbyeDPI, другой Zapret, "
    "VPN на базе WinDivert) и запустите снова. Если не помогает — перезагрузите компьютер"
)

_DRIVER_FILE_NOT_FOUND_CAUSE = "Windows не нашла файл драйвера, когда загружала его"
_DRIVER_FILE_NOT_FOUND_SOLUTION = (
    "Перезагрузите компьютер и запустите снова. Если не помогает — добавьте папку программы "
    "в исключения антивируса и переустановите программу"
)

# Сколько ждать перед запуском, пока служба драйвера закончит выгружаться.
_WINDIVERT_PRESPAWN_WAIT_SECONDS = 3.0


@dataclass(frozen=True, slots=True)
class WinDivertErrorRecord:
    """Декларативное описание одного Win32-кода ошибки WinDivert."""

    code: int
    cause: str                  # базовая причина (для diagnose_winws_exit fallback)
    solution: str               # базовое решение
    auto_fix_action: Optional[str] = None  # безопасное авто-действие или None


WINDIVERT_ERROR_TABLE: dict[int, WinDivertErrorRecord] = {
    record.code: record
    for record in (
        WinDivertErrorRecord(
            code=_ERROR_FILE_NOT_FOUND,
            cause=_DRIVER_FILE_NOT_FOUND_CAUSE,
            solution=_DRIVER_FILE_NOT_FOUND_SOLUTION,
        ),
        WinDivertErrorRecord(
            code=_ERROR_PATH_NOT_FOUND,
            cause=_DRIVER_FILE_NOT_FOUND_CAUSE,
            solution=_DRIVER_FILE_NOT_FOUND_SOLUTION,
        ),
        WinDivertErrorRecord(
            code=_ERROR_ACCESS_DENIED,
            cause="Отказано в доступе к WinDivert",
            solution="Проверьте антивирус и запустите от имени администратора",
        ),
        WinDivertErrorRecord(
            code=_ERROR_NOT_ENOUGH_MEMORY,
            cause="Недостаточно системной памяти для WinDivert",
            solution="Закройте лишние программы и перезагрузите компьютер",
        ),
        WinDivertErrorRecord(
            code=_ERROR_GEN_FAILURE,
            cause="Общая ошибка устройства",
            solution="Перезагрузите компьютер и проверьте сетевые адаптеры",
        ),
        WinDivertErrorRecord(
            code=_ERROR_INVALID_PARAMETER,
            cause="Ошибка в параметрах фильтра или Lua-скрипта",
            solution="Проверьте настройки стратегии — возможно повреждён пресет",
        ),
        WinDivertErrorRecord(
            code=_ERROR_BAD_PATHNAME,
            cause="Не найден файл драйвера WinDivert",
            solution="Переустановите программу или проверьте антивирус",
        ),
        WinDivertErrorRecord(
            code=_ERROR_NO_SUCH_DEVICE,
            cause="Драйвер обхода (WinDivert) сейчас выгружается или ещё не готов, и открыть его нельзя",
            solution=(
                "Закройте другие программы обхода блокировок и повторите запуск через несколько секунд. "
                "Если не помогает — перезагрузите компьютер"
            ),
        ),
        *(
            WinDivertErrorRecord(
                code=code,
                cause="Антивирус считает драйвер обхода (WinDivert) угрозой и не даёт его открыть",
                solution=(
                    "Добавьте папку Zapret в исключения антивируса, верните Monkey64.sys из карантина и запустите снова. "
                    "Драйвер меняет сетевые пакеты, поэтому антивирусы часто принимают его за вредный"
                ),
            )
            for code in (_ERROR_VIRUS_INFECTED, _ERROR_VIRUS_DELETED)
        ),
        WinDivertErrorRecord(
            code=_ERROR_INVALID_IMAGE_HASH,
            cause="Подпись драйвера WinDivert не прошла проверку",
            solution="Отключите Secure Boot или включите тестовый режим: bcdedit /set testsigning on",
        ),
        WinDivertErrorRecord(
            code=_ERROR_DRIVER_FAILED_PRIOR_UNLOAD,
            cause="Старая версия драйвера WinDivert всё ещё загружена в память",
            solution="Перезагрузите компьютер для выгрузки старого драйвера",
        ),
        WinDivertErrorRecord(
            code=_ERROR_SERVICE_DISABLED,
            cause="WinDivert не может запустить службу драйвера",
            solution="Перезагрузите компьютер. Если не помогает — проверьте Secure Boot и антивирус",
        ),
        WinDivertErrorRecord(
            code=_ERROR_SERVICE_DOES_NOT_EXIST,
            cause="Служба WinDivert не найдена в системе",
            solution="Переустановите программу",
        ),
        WinDivertErrorRecord(
            code=_ERROR_PROCESS_ABORTED,
            cause="Драйвер WinDivert аварийно завершился при запуске",
            solution="Переустановите программу и перезагрузите компьютер",
        ),
        WinDivertErrorRecord(
            code=_ERROR_SERVICE_DEPENDENCY_FAIL,
            cause="Зависимая служба Windows Filtering Platform не запущена",
            solution="Перезагрузите компьютер",
        ),
        WinDivertErrorRecord(
            code=_ERROR_SERVICE_MARKED_FOR_DELETE,
            cause="Служба WinDivert помечена на удаление",
            solution="Подождите несколько секунд и повторите запуск, либо перезагрузите компьютер",
        ),
        WinDivertErrorRecord(
            code=_ERROR_NOT_SAFEBOOT_SERVICE,
            cause="Windows запущена в безопасном режиме, драйвер обхода в нём не работает",
            solution="Перезагрузите компьютер в обычном режиме",
        ),
        WinDivertErrorRecord(
            code=_ERROR_BAD_STUB_DATA,
            cause="Windows не смогла создать службу драйвера обхода: в запрос вмешалась другая программа",
            solution=(
                "Чаще всего это антивирус, например 360 Total Security: добавьте папку Zapret в его доверенные файлы, "
                "перезагрузите компьютер и запустите обход снова"
            ),
        ),
        WinDivertErrorRecord(
            code=_ERROR_DRIVER_BLOCKED,
            cause="Windows не даёт загрузить драйвер обхода",
            solution=(
                "Нажмите «Исправить»: программа выключит «Список блокировки уязвимых драйверов Майкрософт», "
                "после этого перезагрузите компьютер. То же вручную: Безопасность Windows → Безопасность "
                "устройства → Изоляция ядра"
            ),
            auto_fix_action="driver_blocklist_off",
        ),
        WinDivertErrorRecord(
            code=_FWP_E_ALREADY_EXISTS,
            cause="Windows не приняла фильтры обхода (WinDivert): такие уже стоят, их держит другая программа",
            solution=_WFP_LEFTOVERS_SOLUTION,
        ),
        WinDivertErrorRecord(
            code=_FWP_E_IN_USE,
            cause="Windows не приняла фильтры обхода (WinDivert): отвечает, что они заняты",
            solution=_WFP_LEFTOVERS_SOLUTION,
        ),
        WinDivertErrorRecord(
            code=_ERROR_EPT_S_NOT_REGISTERED,
            cause="Служба WinDivert ещё не зарегистрирована в системе (временная гонка SCM)",
            solution="Подождите пару секунд и повторите запуск",
        ),
    )
}

def format_windows_error_code(code: int) -> str:
    """Код Windows в виде, пригодном для показа пользователю.

    Обычные Win32-коды остаются десятичными, а HRESULT/NTSTATUS (FWP_E_*,
    STATUS_*) дополняются шестнадцатеричной записью: в таком виде их узнают и
    ищут в документации, тогда как голое ``2151092240`` не говорит ничего.
    """
    value = int(code)
    if value < 0 or value > 0xFFFF:
        return f"{value} / 0x{value & 0xFFFFFFFF:08X}"
    return str(value)


def describe_windivert_error(code: int) -> str:
    """Пользовательский текст (ru) для Win32-кода ошибки WinDivert.

    Всегда содержит номер кода.
    """
    error_code = int(code)
    record = WINDIVERT_ERROR_TABLE.get(error_code)
    code_text = format_windows_error_code(error_code)
    if record is not None:
        return f"{record.cause} (код {code_text}). {record.solution}"
    return f"Ошибка WinDivert (код {code_text})"


def driver_facts_line() -> str:
    """Факты о драйвере одной строкой для журнала: по ней видно причину отказа WinDivert.

    Без неё по журналу нельзя было отличить «файла нет», «служба указывает на
    чужую папку» и «файл на месте, но его не отдаёт антивирус» (2026-12-22).
    """
    from config.runtime_layout import APPLICATION_PATHS
    from platforms.windows.machine_facts import service_image_path
    from winws_runtime.engine import driver, winapi

    facts: list[str] = []
    for name in ("WinDivert.dll", "Monkey64.sys"):
        path = APPLICATION_PATHS.exe_dir / name
        try:
            with open(path, "rb") as stream:
                facts.append(f"{name}: читается, {len(stream.read())} Б")
        except OSError as exc:
            facts.append(f"{name}: не читается ({exc.strerror or exc}, код {getattr(exc, 'winerror', None) or exc.errno})")

    found = False
    for name in driver.DRIVER_SERVICE_NAMES:
        try:
            info = winapi.query_service(name)
        except Exception as exc:
            facts.append(f"служба {name}: не удалось узнать ({exc})")
            found = True
            continue
        if info is None:
            continue
        found = True
        file_state = "файла нет" if driver.driver_file_is_missing(info.image_path) else "файл есть"
        registry = "" if service_image_path(name) else ", записи в реестре нет"
        facts.append(
            f"служба {name}: состояние {info.state}, запуск {info.start_type}, "
            f"путь {info.image_path or 'не указан'} ({file_state}{registry})"
        )
    if not found:
        facts.append("служб драйвера нет")

    try:
        from winws_runtime.health.antivirus_detection import _detect_active_antivirus

        facts.append(f"антивирус: {_detect_active_antivirus() or 'не найден'}")
    except Exception:
        hidden_error()
    # «на объект ссылаются другие объекты» (0x8032000A) не проходит само: видно, чьи фильтры остались в Windows
    # и работает ли рядом защита игры
    from winws_runtime.health.game_protection import running_game_protection
    from winws_runtime.health.wfp_holders import wfp_holders_facts

    protection = running_game_protection()
    facts.append(f"защита игр: {', '.join(protection) if protection else 'не работает'}")

    held = wfp_holders_facts()
    if held:
        facts.append(held)
    return "Драйвер: " + "; ".join(facts)


# ---------------------------------------------------------------------------
#  Проверка службы драйвера перед запуском
# ---------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class WinDivertReadinessResult:
    """Итог проверки службы драйвера WinDivert перед запуском движка."""

    ready: bool
    blocker: str = ""                    # что мешает: stop_pending / stuck_entry
    service: str = ""                    # имя службы драйвера, если она мешает
    description: str = ""                # человеко-читаемое описание провала
    conflict_hint: str = ""              # подсказка о найденном конфликте, если есть


def describe_windivert_conflict_hint() -> str:
    """Ищет программу, реально держащую WinDivert, только в ветке ошибки."""
    try:
        from winws_runtime.health.launch_conflicts import build_windivert_conflict_hint

        return str(build_windivert_conflict_hint() or "")
    except Exception:
        hidden_error()
        return ""


def ensure_windivert_ready_before_spawn(
    *,
    max_wait_seconds: float = _WINDIVERT_PRESPAWN_WAIT_SECONDS,
) -> WinDivertReadinessResult:
    """Проверяет перед запуском, что служба драйвера не застряла.

    Проверка читает состояние службы у диспетчера служб и убирает остановленную
    запись, файла которой больше нет. Сам драйвер программа не открывает и не ставит: это делает winws, у которого есть
    своя защита от гонок запуска.

    Запуску мешают ровно два состояния (оба воспроизведены на живой Windows):
    драйвер «останавливается», потому что его остановили при живом winws, и
    запись «остановлена и помечена на удаление», потому что её хэндл держит
    другая программа. Оба проходят сами, как только исчезает причина, поэтому
    проверка даёт им до ``max_wait_seconds``. Отсутствие службы и работающий
    драйвер — нормальные состояния.
    """
    try:
        from winws_runtime.runtime.system_ops import ensure_tcp_timestamps_runtime

        ensure_tcp_timestamps_runtime()  # стратегии с tcp_ts без меток времени ломают соединения
    except Exception:
        hidden_error()
    try:
        from winws_runtime.runtime.system_ops import ensure_windivert_driver_startable_runtime

        preflight = ensure_windivert_driver_startable_runtime(wait_seconds=max_wait_seconds)
    except Exception:
        hidden_error()
        return WinDivertReadinessResult(ready=True)

    if preflight.ok:
        return WinDivertReadinessResult(ready=True)

    conflict_hint = describe_windivert_conflict_hint()
    base_message = str(preflight.message or "Служба драйвера WinDivert не готова к запуску")
    description = f"{base_message}. {conflict_hint}" if conflict_hint else base_message
    return WinDivertReadinessResult(
        ready=False,
        blocker=str(preflight.blocker or ""),
        service=str(preflight.service or ""),
        description=description,
        conflict_hint=conflict_hint,
    )
