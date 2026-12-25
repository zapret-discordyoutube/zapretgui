"""Which checks are running now, whoever began them: a page or zapret-cli.

A page stops its own check itself (it also knows about one that still waits in its queue). A check given from outside has no
page, so the start of Zapret and «check stop» find it here.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any

SITES = "run"  # BlockCheck
STRATEGY = "find"  # the search for a strategy


class CheckBusy(Exception):
    """Another check is running: both would switch the engine and spoil each other's measurements."""


@dataclass(eq=False, slots=True)
class RunningCheck:
    kind: str
    worker: Any
    from_window: bool
    target: str = ""
    progress: dict[str, Any] = field(default_factory=dict)
    # A person started Zapret meanwhile: the check must not start it a second time when it ends.
    keep_runtime: bool = False


_lock = threading.Lock()
_running: list[RunningCheck] = []


def begin(kind: str, worker, *, from_window: bool, target: str = "") -> RunningCheck:
    check = RunningCheck(kind, worker, from_window, target)
    with _lock:
        # the pages have a queue of their own, so two different checks of the window never meet
        if any(other.kind == kind or not (other.from_window and from_window) for other in _running):
            raise CheckBusy
        _running.append(check)
    return check


def end(check: RunningCheck) -> None:
    with _lock:
        if check in _running:
            _running.remove(check)


def active() -> tuple[RunningCheck, ...]:
    with _lock:
        return tuple(_running)


def stop_all() -> int:
    checks = active()
    for check in checks:
        check.worker.stop()
    return len(checks)


def stop_given_from_outside() -> bool:
    """Before a start of Zapret: True while such a check is still running."""
    checks = [check for check in active() if not check.from_window]
    for check in checks:
        check.keep_runtime = True
        check.worker.stop()
    return bool(checks)


__all__ = ["SITES", "STRATEGY", "CheckBusy", "RunningCheck", "active", "begin", "end", "stop_all", "stop_given_from_outside"]
