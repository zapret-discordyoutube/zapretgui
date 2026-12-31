"""Errors the program steps over on purpose (``except Exception: pass``): counted here, so that somebody sees them.

Owner 2026-12-31: before the Stable every module must show its flaws. About 1900 places of the program took an error and went on
without a word: neither the journal nor the report database knew. The behaviour of such a place stays as it was, it only calls
``hidden_error()`` first; a line of the journal below WARNING written while an error is being handled is counted by itself
(log.log). The first case of a kind goes into the journal, the numbers go to the report database (reports.public.Service).

A new place without the call is refused by app.architecture_checks. This module knows nothing of the program: everything may
import it.
"""

from __future__ import annotations

import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass

MAX_KINDS = 300  # kinds in one run: a broken loop with a new error each time takes no memory

_lock = threading.Lock()
_rows: dict[tuple[str, str], "HiddenError"] = {}
_listener: Callable[["HiddenError"], None] | None = None


@dataclass(slots=True)
class HiddenError:
    place: str  # module.function
    kind: str   # ValueError, OSError 5
    text: str
    count: int = 0
    told: int = 0  # of them already given to take()


def hidden_error() -> None:
    """The error of the ``except`` this is called from."""
    error = sys.exc_info()[1]
    if error is not None:
        frame = sys._getframe(1)
        note(f"{frame.f_globals.get('__name__') or '?'}.{frame.f_code.co_name}", error)


def note(place: str, error: BaseException) -> None:
    if isinstance(error, RuntimeError) and "has been deleted" in str(error):
        return  # a widget that is already gone: the ordinary end of a page, not an error
    if type(error).__name__ == "CancelledError":
        return  # a task of asyncio that was told to stop: nobody failed
    if getattr(error, "winerror", None) == 2 and getattr(error, "filename", None) is None:
        return  # no such key in the registry: the usual answer to "is it installed" (22.0.1.154: 500 of 1855 people)
    code = getattr(error, "winerror", None) or getattr(error, "errno", None)
    kind = type(error).__name__ + (f" {code}" if isinstance(code, int) else "")
    with _lock:
        row = _rows.get((place, kind))
        if row is None:
            if len(_rows) >= MAX_KINDS:
                return
            row = _rows[place, kind] = HiddenError(place[:160], kind[:60], "")
        row.count += 1
        first, listener = row.count == 1, _listener
        if first:
            try:
                row.text = str(error).strip().split("\n", 1)[0][:200]
            except Exception:
                row.text = "?"  # an error that cannot even be printed
    if first and listener is not None:
        listener(row)


def listen(listener: Callable[[HiddenError], None]) -> None:
    """The journal: told about each new kind; about those of the start too."""
    global _listener
    with _lock:
        _listener = listener
        before = list(_rows.values())
    for row in before:
        listener(row)


def take(*, everything: bool = False) -> list[tuple[str, str, str, int]]:
    """(place, kind, text, how many since the last take). New kinds; with ``everything`` (the exit) also the repeats of the old."""
    with _lock:
        out = []
        for row in _rows.values():
            if row.count > row.told and (everything or not row.told):
                out.append((row.place, row.kind, row.text, row.count - row.told))
                row.told = row.count
        return out


__all__ = ["HiddenError", "hidden_error", "listen", "note", "take"]
