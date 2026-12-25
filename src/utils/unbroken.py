"""A change of the system that must not be cut in the middle by the exit of the program.

``with unbroken("запись DNS"):`` — the exit waits for the block to end (``close``), and a block that has not begun yet does not
begin any more. Only for short writes in several steps: waiting for the network stays outside.
"""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager

CLOSE_TIMEOUT_S = 8.0

_changed = threading.Condition()
_running: list[str] = []
_closed = False


class ProgramCloses(RuntimeError):
    """The program is closing: the change has not begun, the system stays as it was."""


@contextmanager
def unbroken(what: str):
    with _changed:
        if _closed:
            raise ProgramCloses(f"программа закрывается, {what} не началась")
        _running.append(what)
    try:
        yield
    finally:
        with _changed:
            _running.remove(what)
            _changed.notify_all()


def close(timeout_s: float = CLOSE_TIMEOUT_S) -> tuple[list[str], float]:
    """No new changes from now on; waits for the ones that go. Returns those that did not end and how long it waited."""
    global _closed
    started = time.monotonic()
    with _changed:
        _closed = True
        _changed.wait_for(lambda: not _running, timeout=max(0.0, float(timeout_s)))
        return list(_running), time.monotonic() - started


__all__ = ["CLOSE_TIMEOUT_S", "ProgramCloses", "close", "unbroken"]
