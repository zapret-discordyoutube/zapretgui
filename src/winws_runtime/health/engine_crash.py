"""Падение движка (0xC0000005 и подобные): какой модуль упал, знает журнал Windows — запись появляется через секунду-две.

Отчёты 2026-12: пять человек с кодом 3221225477 при запуске оркестратора, вывод движка пуст, и по отчёту не видно, упал
сам winws2 или чужая библиотека внутри него (антивирус, оверлей). Запись «Application Error» называет модуль и смещение.
"""

from __future__ import annotations

import threading
import time

from log.log import log
from utils.hidden_errors import hidden_error

_WAIT_S = 8.0
_PAUSE_S = 1.0


def is_crash_code(code: int) -> bool:
    """Код завершения — необработанное исключение Windows (0xC…), а не выход самой программы. 0xFFFFFFFF — движок закрыла другая
    программа или диспетчер задач: четыре таких отчёта 26–30.12.2026 были названы падением."""
    return 0xC0000000 <= (int(code) & 0xFFFFFFFF) < 0xD0000000


def crash_record(process_name: str, *, wait_s: float = _WAIT_S) -> str:
    """Запись Windows об аварии процесса одной строкой; пусто — за ``wait_s`` она не появилась."""
    from utils.windows_event_log import get_recent_application_error_messages

    until = time.monotonic() + wait_s
    while True:
        try:
            messages = get_recent_application_error_messages(process_name=process_name, minutes_back=1, max_events=1)
        except Exception:
            hidden_error()
            return ""
        if messages:
            return " ".join(str(messages[0]).split())[:450]
        if time.monotonic() >= until:
            return ""
        time.sleep(_PAUSE_S)


def report_engine_crash(process_name: str, code: int, summary: dict) -> threading.Thread:
    """В фоне: дождаться записи Windows, написать её в журнал и только потом отправить автоотчёт с этим журналом."""

    def work() -> None:
        record = crash_record(process_name)
        hex_code = f"0x{int(code) & 0xFFFFFFFF:08X}"
        from platforms.windows.strangers import text as strangers

        log("; ".join(filter(None, (f"Падение {process_name} ({hex_code}), запись Windows: {record or 'не появилась'}", strangers()))), "WARNING")
        from reports.public import request_log_upload

        request_log_upload("engine", summary)

    thread = threading.Thread(target=work, name="engine-crash-record", daemon=True)
    thread.start()
    return thread


def report_check_crash(process_name: str, code: int) -> bool:
    """Движок упал уже на проверке пресета (--dry-run): то же, что при аварии в работе. False — это не авария."""
    if not is_crash_code(code):
        return False
    report_engine_crash(process_name, code, {"preset_check": process_name, "exit_code": int(code)})
    return True


__all__ = ["crash_record", "is_crash_code", "report_check_crash", "report_engine_crash"]
