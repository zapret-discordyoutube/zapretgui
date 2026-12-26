"""Starts an engine program (winws2.exe, winws.exe). The one place where the three starters create the process.

Windows sometimes refuses for a moment: an antivirus reads the file, or the file is still held after an update. In a report of
22.0.1.122 the same winws2.exe had checked the preset 0.3 s before the refusal, and the person was left with «Отказано в
доступе» after one attempt. So a refusal is tried again before it becomes an error.
"""

from __future__ import annotations

import os
import subprocess
import time
from collections.abc import Callable
from typing import TypeVar

from log.log import log

# ERROR_ACCESS_DENIED, ERROR_SHARING_VIOLATION
_REFUSED = frozenset({5, 32})
RETRY_PAUSES_S = (0.3, 1.0)
_T = TypeVar("_T")


def spawn_engine(cmd: list[str], **options) -> subprocess.Popen:
    """subprocess.Popen with patience; the last refusal goes to the caller as it is."""
    return _patiently(cmd[0], lambda: subprocess.Popen(cmd, **options))


def run_engine_check(cmd: list[str], **options) -> subprocess.CompletedProcess:
    """subprocess.run with the same patience: the check of a preset starts the same file a moment before the engine."""
    return _patiently(cmd[0], lambda: subprocess.run(cmd, **options))


def _patiently(exe: str, start: Callable[[], _T]) -> _T:
    name = os.path.basename(exe)
    refusals = 0
    while True:
        try:
            result = start()
        except OSError as exc:
            code = getattr(exc, "winerror", None)
            if code not in _REFUSED or refusals >= len(RETRY_PAUSES_S):
                raise
            log(f"Windows не дала запустить {name} (код {code}: {exc.strerror}), "
                f"пробуем ещё раз через {RETRY_PAUSES_S[refusals]} с", "INFO")
            time.sleep(RETRY_PAUSES_S[refusals])
            refusals += 1
            continue
        if refusals:
            log(f"Windows дала запустить {name} с попытки {refusals + 1}", "INFO")
        return result


__all__ = ["RETRY_PAUSES_S", "run_engine_check", "spawn_engine"]
