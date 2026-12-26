"""Talks to Windows Explorer about the tray icon in a thread of its own.

Shell_NotifyIcon waits for the answer of Explorer. While Explorer is busy (sign-in, a disk at 100 %, a hung panel) the wait lasts
seconds, and until 22.0.1.126 it stood in the thread of the window: about 45 people in the reports of 22.0.1.80-124 had a window
that did not answer because the icon was being added, changed or removed.

The window only says what it wants. The order of the wishes is kept; of several changes in a row only the last one matters.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Callable

from log.log import log

ADD, CHANGE, BALLOON, REMOVE = "add", "change", "balloon", "remove"
# a minute of frequent tries: longer than that Explorer does not wake up even on a slow disk; after it the tries go on, but seldom
QUICK_TRIES = 30
QUICK_PAUSE_S = 2.0
SLOW_PAUSE_S = 30.0


class TrayShell:
    """put_icon(data) -> code of Windows (0: accepted), change(data), remove(data): the calls of Windows, only from this thread.

    panel_words(data): what is known about the taskbar and the refused icon, for the journal."""

    def __init__(self, put_icon: Callable[[object], int], change: Callable[[object], object], remove: Callable[[object], object],
                 panel_words: Callable[[object], str]) -> None:
        self._put_icon, self._change, self._remove, self._panel_words = put_icon, change, remove, panel_words
        self._wishes: deque[tuple[str, object, threading.Event | None]] = deque()
        self._wake = threading.Condition()
        self._thread: threading.Thread | None = None
        self._stopped = False
        self._shown = False
        # what to add while Explorer refuses: built anew for each try, so the icon comes with the newest picture and text
        self._wanted: Callable[[], object | None] | None = None
        self._tries = 0
        self._asked_at = 0.0

    # ---- from the thread of the window: nothing here waits, except remove() with a time ------------------

    def add(self, build: Callable[[], object | None]) -> None:
        self._say(ADD, build)

    def change(self, data) -> None:
        self._say(CHANGE, data)

    def balloon(self, data) -> None:
        self._say(BALLOON, data)

    def remove(self, data, wait_s: float = 0.0) -> bool:
        """wait_s: at the exit the icon must go before the program does; False: Explorer did not answer in time."""
        done = threading.Event()
        self._say(REMOVE, data, done)
        return done.wait(wait_s) if wait_s > 0 else True

    def stop(self) -> None:
        with self._wake:
            self._stopped = True
            self._wake.notify()

    def _say(self, wish: str, value, done: threading.Event | None = None) -> None:
        with self._wake:
            if self._stopped:
                if done is not None:
                    done.set()
                return
            if wish in (CHANGE, BALLOON):
                self._wishes = deque(item for item in self._wishes if item[0] != wish)
            self._wishes.append((wish, value, done))
            if self._thread is None:
                self._thread = threading.Thread(target=self._work, name="tray-icon", daemon=True)
                self._thread.start()
            self._wake.notify()

    # ---- the thread of the icon ---------------------------------------------------------------------------

    def _pause(self) -> float | None:
        if self._wanted is None:
            return None
        return QUICK_PAUSE_S if self._tries < QUICK_TRIES else SLOW_PAUSE_S

    def _work(self) -> None:
        while True:
            with self._wake:
                if not self._wishes and not self._stopped:
                    self._wake.wait(self._pause())
                if self._wishes:
                    wish, value, done = self._wishes.popleft()
                elif self._stopped:
                    return
                else:
                    wish, value, done = "", None, None
            try:
                self._fulfil(wish, value)
            except Exception as exc:
                log(f"Значок в трее: {type(exc).__name__}: {exc}", "WARNING")
            finally:
                if done is not None:
                    done.set()

    def _fulfil(self, wish: str, value) -> None:
        if wish == ADD:
            self._wanted, self._tries, self._asked_at = value, 0, time.monotonic()
        elif wish == REMOVE:
            self._wanted = None
            if self._shown:
                self._shown = False
                self._remove(value)
            return
        elif wish:
            if self._shown:
                self._change(value)
            return
        if self._wanted is not None:
            self._try_to_add()

    def _try_to_add(self) -> None:
        data = self._wanted()
        if data is None:  # the window of the icon is gone
            self._wanted = None
            return
        code = self._put_icon(data)
        self._tries += 1
        passed = time.monotonic() - self._asked_at
        if code == 0:
            self._shown, self._wanted = True, None
            if self._tries > 1 or passed > 1:
                log(f"Значок в трее появился с попытки {self._tries}, через {passed:.0f} с", "INFO")
        elif self._tries == QUICK_TRIES:
            log(f"Значок в трее не появился за {passed:.0f} с: Windows отвечает кодом {code}, {self._panel_words(data)}. "
                f"Пробуем дальше раз в {SLOW_PAUSE_S:.0f} с", "WARNING")


__all__ = ["QUICK_TRIES", "TrayShell"]
