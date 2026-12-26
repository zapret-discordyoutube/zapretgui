"""Whether the taskbar hides by itself, and at which edge: the window takes the last known answer and never waits for Explorer.

The frame library (qframelesswindow) asks it on every WM_NCCALCSIZE of a maximized window: a taskbar that hides needs a strip of two
pixels, or it cannot be called up with the mouse. SHAppBarMessage is answered by Explorer. On win10 with Explorer suspended a
maximized window stood for 12.7 s at the start (trial build of 22.0.1.126); at sign-in Explorer is busy with itself for seconds.
"""

from __future__ import annotations

import threading
import time
from typing import Callable

from log.log import log

FRESH_S = 2.0       # a window being resized asks many times a second
LONG_WAIT_S = 1.0   # a wait worth a line in the journal: before, the window stood for this time


class TaskbarAnswers:
    """ask_hidden() and ask_edge(window) talk to Explorer, redo_frame(window) makes Windows ask the window about its frame again."""

    def __init__(self, ask_hidden: Callable[[], bool], ask_edge: Callable[[int], int], redo_frame: Callable[[int], object],
                 no_edge: int) -> None:
        self._ask_hidden, self._ask_edge, self._redo_frame, self._no_edge = ask_hidden, ask_edge, redo_frame, no_edge
        self._known: tuple[bool, int] = (False, no_edge)
        self._window = 0
        self._asked_at = -FRESH_S
        self._wake = threading.Event()
        self._told = False

    def start(self) -> None:
        self._wake.set()
        threading.Thread(target=self._work, name="taskbar-answers", daemon=True).start()

    def hidden(self) -> bool:
        if time.monotonic() - self._asked_at >= FRESH_S:
            self._wake.set()
        return self._known[0]

    def edge(self, window) -> int:
        self.note_window(window)
        return self._known[1]

    def note_window(self, window) -> None:
        """Whose frame to ask about again when a late answer turns out to be different."""
        try:
            self._window = int(window or 0)
        except (TypeError, ValueError):
            pass

    def _work(self) -> None:
        while True:
            self._wake.wait()
            self._wake.clear()
            self._refresh()

    def _refresh(self) -> None:
        began = self._asked_at = time.monotonic()
        try:
            hidden = bool(self._ask_hidden())
            fresh = (hidden, self._ask_edge(self._window) if hidden else self._no_edge)
        except Exception as exc:
            log(f"Панель задач не сказала, скрывается ли она: {type(exc).__name__}: {exc}", "INFO")
            return
        waited, self._asked_at = time.monotonic() - began, time.monotonic()
        if waited >= LONG_WAIT_S and not self._told:
            self._told = True
            log(f"Проводник Windows ответил о панели задач через {waited:.1f} с, окно его не ждало", "INFO")
        changed, self._known = fresh != self._known, fresh
        if changed and self._window:
            self._redo_frame(self._window)


def _redo_frame(window: int) -> None:
    import ctypes
    from ctypes import wintypes

    # NOSIZE | NOMOVE | NOZORDER | NOACTIVATE | FRAMECHANGED | ASYNCWINDOWPOS: the thread of the window does it when it is free
    ctypes.windll.user32.SetWindowPos(wintypes.HWND(window), None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020 | 0x4000)


def answer_for_taskbar(win32_utils) -> TaskbarAnswers | None:
    """Puts the known answers in the place of the questions of the library. None: the library is made in another way."""
    taskbar = getattr(win32_utils, "Taskbar", None)
    ask_hidden, ask_edge = getattr(taskbar, "isAutoHide", None), getattr(taskbar, "getPosition", None)
    if not callable(ask_hidden) or not callable(ask_edge):
        return None
    answers = TaskbarAnswers(ask_hidden, ask_edge, _redo_frame, taskbar.NO_POSITION)
    taskbar.isAutoHide = staticmethod(answers.hidden)
    taskbar.getPosition = staticmethod(answers.edge)
    answers.start()
    return answers


__all__ = ["TaskbarAnswers", "answer_for_taskbar"]
