# winws_runtime/health/post_mortem.py
"""Diagnosis of an unexpected winws/winws2 exit while DPI was running.

At start time the launch flow already has rich diagnostics; this module gives
the same quality of answer for the "process died mid-session" case: the dead
`Popen` still holds the exit code, and (for winws2) the child's output keeps
streaming into the startup-output file until death.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from log.log import log
from winws_runtime.health.silent_exit_probe import (
    format_silent_exit_message,
    probe_silent_exit,
)
from winws_runtime.health.windivert_diagnostics import format_windows_error_code
from winws_runtime.health.winws_output import has_diagnostic_output, relevant_error_line
from winws_runtime.runners.spawn_failure import (
    SpawnFailureKind,
    classify_spawn_failure,
    is_silent_exit,
)
from utils.hidden_errors import hidden_error


_STATUS_ACCESS_VIOLATION = 0xC0000005
_STATUS_STACK_BUFFER_OVERRUN = 0xC0000409
_STATUS_STACK_OVERFLOW = 0xC00000FD
_CRASH_CODES = (_STATUS_ACCESS_VIOLATION, _STATUS_STACK_BUFFER_OVERRUN, _STATUS_STACK_OVERFLOW)
# с этим кодом Windows закрывает программы при выходе из системы и выключении компьютера
_DBG_TERMINATE_PROCESS = 0x40010004
# с такими кодами процесс закрывают снаружи: диспетчер задач и команды Windows — 1, программы на Python — 15, на .NET — -1
_CLOSED_FROM_OUTSIDE_CODES = (1, 15, 0xFFFFFFFF)

_CONSOLE_EVENT_RE = re.compile(r"stop asked by Windows: console event \d+ \(([^)]*)\)")


def is_outside_exit_code(code) -> bool:
    """С таким кодом движок закрывают снаружи; сам winws2 с 1 выходит только при ошибке, и о ней он пишет."""
    return (int(code) & 0xFFFFFFFF) in _CLOSED_FROM_OUTSIDE_CODES


def log_memory_after_stack_overflow(code) -> None:
    """0xC00000FD — и бесконечный вызов самого себя, и нехватка памяти: Windows не дала следующую страницу стека. Отчёт ZAP-FAB9
    (22.0.1.152): в стеке оставалось 5 МБ, а сколько памяти было у Windows, журнал не говорил."""
    if code is None or int(code) & 0xFFFFFFFF != _STATUS_STACK_OVERFLOW:
        return
    from platforms.windows.machine_facts import memory_left

    log(f"Движку не хватило стека (0xC00000FD), сразу после этого: {memory_left() or 'память не прочитана'}", "INFO")


KIND_SESSION_END = "session_end"
KIND_CLOSED_FROM_OUTSIDE = "closed_from_outside"


@dataclass(frozen=True)
class PostMortemDiagnosis:
    message: str
    kind: str


@dataclass(frozen=True)
class PostMortemResolution:
    """Full resolution of one unexpected death: what to tell the user and
    whether an automatic restart is worth trying."""

    message: str
    kind: str
    transient: bool
    exit_code: int


def _first_relevant_output_line(output: str) -> str:
    """Строка вывода для показа пользователю (см. winws_output — единый разбор).

    Здесь fallback идёт с конца: у процесса, прожившего сессию, последняя
    строка ближе к моменту смерти, чем первая.
    """
    return relevant_error_line(output, fallback="last")


def _format_exit_code(exit_code: int) -> str:
    """Единый формат кода Windows (см. windivert_diagnostics)."""
    return format_windows_error_code(exit_code)


def _closed_from_outside(code: int, output: str, prefix: str) -> PostMortemDiagnosis | None:
    """Движок закрыли снаружи: код говорит об этом, а сам движок ни на что не жаловался.

    До 22.0.1.85 такие случаи назывались «Ошибка WinDivert (код 1). we have 0 user defined desync template(s)»
    (больше 30 человек в отчётах 2026-12-22): причиной показывалась первая строка обычного запуска.
    """
    from winws_runtime.engine.process_control import ENGINE_KILL_EXIT_CODE

    value = code & 0xFFFFFFFF
    if value == ENGINE_KILL_EXIT_CODE:
        # этот код ставит только сам Zapret, а эта копия движок не закрывала
        return PostMortemDiagnosis(
            message=f"{prefix}: его закрыла другая копия Zapret, она открыта одновременно с этой (код {value}). Оставьте одну копию",
            kind=KIND_CLOSED_FROM_OUTSIDE,
        )
    if value != _DBG_TERMINATE_PROCESS and value not in _CLOSED_FROM_OUTSIDE_CODES:
        return None
    code_text = _format_exit_code(value)
    if value == _DBG_TERMINATE_PROCESS:
        # этот код ставит только Windows, что бы движок ни писал раньше: выключение компьютера считалось сбоем движка из-за
        # строк «(nonfatal) cannot apply dupsid…» и «load: …» (отчёты 26.12.2026: пять человек)
        return PostMortemDiagnosis(
            message=f"{prefix}: Windows закрыла его вместе с сеансом — выход из системы или выключение компьютера (код {code_text})",
            kind=KIND_SESSION_END,
        )
    if not has_diagnostic_output(output) or relevant_error_line(output, fallback="none"):
        return None  # вывода, кроме версии, нет — причину ищут пробы молчаливого отказа; есть ошибка — говорит она
    return PostMortemDiagnosis(
        message=(
            f"{prefix}: похоже, его закрыла другая программа или диспетчер задач (код {code_text}), сам он об ошибке не "
            "сообщал. Если вы его не закрывали, проверьте антивирус и другие программы обхода блокировок"
        ),
        kind=KIND_CLOSED_FROM_OUTSIDE,
    )


def _stopped_by_command(code: int, output: str, prefix: str) -> PostMortemDiagnosis | None:
    """Движок вышел сам и без ошибки (код 0): его попросили остановиться, а наша программа этого не делала.

    Отчёты 22.0.1.86 и .95: человек видел только «неожиданно завершился (код 0): TERM received !»."""
    if code != 0 or "TERM received" not in output:
        return None
    asked = _CONSOLE_EVENT_RE.search(output)
    if asked:
        return PostMortemDiagnosis(
            message=f"{prefix}: его попросила закрыться сама Windows ({asked.group(1)})", kind=KIND_CLOSED_FROM_OUTSIDE)
    from winws_runtime.runtime.process_probe import other_zapret_programs

    try:
        others = other_zapret_programs()
    except Exception as exc:
        log(f"Не удалось посмотреть, какие ещё копии Zapret работают: {exc}", "DEBUG")
        others = []
    where = f" Сейчас работает ещё: {', '.join(others[:3])}." if others else ""
    return PostMortemDiagnosis(
        message=(
            f"{prefix}: ему пришла команда остановиться, но не от этой программы. Чаще всего так делает вторая копия Zapret."
            f"{where} Закройте лишнюю копию и включите обход снова"
        ),
        kind=KIND_CLOSED_FROM_OUTSIDE,
    )


def closed_at_start_message(exit_code, output: str) -> str:
    """Движок закрыли снаружи сразу после запуска; пусто — не этот случай.

    Код 1 здесь не показателен: с ним winws2 и сам выходит при ошибке настроек. Свой код -1 у него не бывает
    (отчёт 22.0.1.88: «winws2 завершился сразу (код 4294967295): Loading hostlist …/github.txt» — причиной
    называлась последняя строка обычной загрузки).
    """
    try:
        code = int(exit_code) & 0xFFFFFFFF
    except (TypeError, ValueError):
        return ""
    if code == 1:
        return ""
    closed = _closed_from_outside(code, str(output or ""), "движок закрылся сразу после запуска")
    return closed.message if closed is not None else ""


def diagnose_unexpected_winws_exit(
    exit_code,
    output: str = "",
    *,
    exe_name: str,
    exe_path: str = "",
) -> PostMortemDiagnosis:
    """Builds a user-facing cause for a process that died while DPI was running.

    `exe_path` нужен пробам молчаливого отказа: по нему проверяется, на месте
    ли сам файл и не срабатывал ли по нему Defender. Без пути эти проверки
    просто не выполняются и в отчёт не попадают.
    """
    try:
        code = int(exit_code)
    except Exception:
        hidden_error()
        code = -1
    output_text = str(output or "")
    exe = str(exe_name or "winws").strip() or "winws"
    prefix = f"{exe} неожиданно завершился во время работы"

    # запись движка о своём падении: место, регистры, вызовы (движок из 22.0.1.97)
    for line in output_text.splitlines():
        if line.startswith("CRASH "):
            log(f"{exe}: {line.strip()}", "WARNING")
    if code & 0xFFFFFFFF in _CRASH_CODES and "CRASH " not in output_text:
        last = next((x.strip() for x in reversed(output_text.splitlines()) if x.strip()), "")
        log(f"{exe}: записи о падении движок не оставил (его вывод: {len(output_text)} символов, последняя строка: {last[:200]})", "WARNING")

    log_memory_after_stack_overflow(code)

    closed = _closed_from_outside(code, output_text, prefix) or _stopped_by_command(code, output_text, prefix)
    if closed is not None:
        return closed

    # 1. The start-time diagnosis parses windivert stderr text; it also covers
    # "driver was unloaded/disabled externally" because winws logs a windivert
    # error right before dying.
    from winws_runtime.health.process_health_check import diagnose_winws_exit

    try:
        diag = diagnose_winws_exit(code, output_text)
    except Exception:
        hidden_error()
        diag = None
    if diag is not None:
        cause = str(getattr(diag, "cause", "") or "").strip()
        solution = str(getattr(diag, "solution", "") or "").strip()
        if cause:
            message = f"{prefix}: {cause}"
            if solution:
                message = f"{message}. {solution}"
            return PostMortemDiagnosis(message=message, kind="diagnosed")

    # 2. Mid-session specials the start-time diagnosis does not know about.
    if is_silent_exit(code, output_text):
        # Процесс умер молча: причину устанавливают пробы, а не догадка.
        report = probe_silent_exit(exe_path=str(exe_path or ""), process_name=exe)
        log(f"Silent exit probe: {report.log_summary()}", "DEBUG")
        detail = format_silent_exit_message(report, exe_name=exe, exit_code=code)
        return PostMortemDiagnosis(
            message=f"{prefix}. {detail}",
            kind=SpawnFailureKind.SILENT_EXIT.value,
        )
    if code & 0xFFFFFFFF in _CRASH_CODES:
        return PostMortemDiagnosis(
            message=(
                f"{prefix}: аварийное завершение (код {_format_exit_code(code)}). "
                "Если повторяется — сохраните лог и сообщите о проблеме."
            ),
            kind="crash",
        )

    classification = classify_spawn_failure(code, output_text)
    if classification.kind == SpawnFailureKind.TRANSIENT_DLL_INIT:
        return PostMortemDiagnosis(
            message=(
                f"{prefix}: Windows не смогла инициализировать DLL "
                f"(код {_format_exit_code(code)}). Попробуйте запустить снова."
            ),
            kind=classification.kind.value,
        )
    if classification.kind == SpawnFailureKind.WINDIVERT_SYSTEM:
        detail = _first_relevant_output_line(output_text)
        message = f"{prefix}: системная ошибка WinDivert (код {_format_exit_code(code)})"
        if detail:
            message = f"{message}: {detail[:200]}"
        return PostMortemDiagnosis(message=message, kind=classification.kind.value)

    # 3. Generic fallback with the most relevant output line.
    detail = _first_relevant_output_line(output_text)
    message = f"{prefix} (код {_format_exit_code(code)})"
    if detail:
        message = f"{message}: {detail[:200]}"
    return PostMortemDiagnosis(message=message, kind="unknown")


def resolve_unexpected_exit() -> PostMortemResolution | None:
    """Structured post-mortem for the current runner's dead process.

    Returns None (and stays completely silent) when:
    - an external winws scan (BlockCheck) is active — the scanner owns the
      winws lifecycle for that window;
    - there is no runner instance;
    - the tracked process object is absent or still alive.
    No logging side effects: publication is the caller's decision.
    """
    from winws_runtime.runtime.scan_guard import is_external_winws_scan_active

    if is_external_winws_scan_active():
        return None

    try:
        from platforms import current as current_platform

        runner = current_platform().engine.current_runner()
    except Exception:
        hidden_error()
        runner = None
    if runner is None:
        return None

    try:
        snapshot = runner.build_post_mortem_snapshot()
    except Exception as exc:
        log(f"Post-mortem snapshot failed: {exc}", "DEBUG")
        snapshot = None
    if not snapshot:
        return None

    import os

    exit_code = snapshot.get("exit_code")
    output = snapshot.get("output") or ""
    exe_path = str(getattr(runner, "winws_exe", "") or "")
    exe_name = os.path.basename(exe_path) or "winws"
    diagnosis = diagnose_unexpected_winws_exit(
        exit_code,
        output,
        exe_name=exe_name,
        exe_path=exe_path,
    )
    strategy_name = str(snapshot.get("strategy_name") or "").strip()
    if strategy_name:
        log(f"Unexpected exit of '{strategy_name}' diagnosed as: {diagnosis.kind}", "INFO")

    try:
        code = int(exit_code)
    except Exception:
        hidden_error()
        code = -1
    transient = (
        diagnosis.kind not in (SpawnFailureKind.SILENT_EXIT.value, "crash")
        and classify_spawn_failure(code, output).retryable
    )
    return PostMortemResolution(
        message=diagnosis.message,
        kind=diagnosis.kind,
        transient=transient,
        exit_code=code,
    )


def resolve_unexpected_exit_message() -> str:
    """Diagnoser hook for LaunchRuntimeService (poll-path detection).

    Returns "" when no post-mortem data is available — the caller then keeps
    its generic message and no ERROR is logged.
    """
    resolution = resolve_unexpected_exit()
    if resolution is None:
        return ""
    # The single user-facing publication for this death event (ERROR → toast).
    log(resolution.message, "ERROR")
    return resolution.message
