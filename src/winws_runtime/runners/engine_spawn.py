"""Starts an engine program (winws2.exe, winws.exe). The one place where the three starters create the process.

Windows sometimes refuses for a moment: an antivirus reads the file, or the file is still held after an update. In a report of
22.0.1.122 the same winws2.exe had checked the preset 0.3 s before the refusal, and the person was left with «Отказано в
доступе» after one attempt. So a refusal is tried again before it becomes an error.
"""

from __future__ import annotations

import os
import subprocess
import time

from log.log import log

# ERROR_ACCESS_DENIED, ERROR_SHARING_VIOLATION
_REFUSED = frozenset({5, 32})
RETRY_PAUSES_S = (0.3, 1.0)


def spawn_engine(cmd: list[str], **options) -> subprocess.Popen:
    """subprocess.Popen with patience; the last refusal goes to the caller as it is."""
    started = time.monotonic()
    refusals = 0
    while True:
        try:
            process = subprocess.Popen(cmd, **options)
        except OSError as exc:
            code = getattr(exc, "winerror", None)
            if code not in _REFUSED or refusals >= len(RETRY_PAUSES_S):
                raise
            log(f"Windows не дала запустить {os.path.basename(cmd[0])} (код {code}: {exc.strerror}), "
                f"пробуем ещё раз через {RETRY_PAUSES_S[refusals]} с", "INFO")
            time.sleep(RETRY_PAUSES_S[refusals])
            refusals += 1
            continue
        if refusals:
            log(f"Windows дала запустить {os.path.basename(cmd[0])} с попытки {refusals + 1}, "
                f"через {time.monotonic() - started:.1f} с", "INFO")
        return process


__all__ = ["RETRY_PAUSES_S", "spawn_engine"]
