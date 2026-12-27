"""Пульс программы: отдельный поток, который только спит и отмечается.

Наблюдатель окна (ui.ui_freeze_watchdog) судил обо всей программе по себе: опоздал он — значит, стояла она. Но он спрашивает
Windows о процессах, диске и цепочке ожидания и может застрять в таком вопросе один: у человека с 22.0.1.133 «вся программа
стояла 11,4 с», а в журнале за эти секунды девять строк от других потоков. Пульс ни о чём Windows не спрашивает, поэтому его
молчание и есть остановка программы.
"""

from __future__ import annotations

import threading
import time
from collections import deque

INTERVAL_S = 0.5
_KEPT = 600  # пять минут отметок: дольше между двумя шагами наблюдателя не бывает


class Pulse:
    def __init__(self, *, interval: float = INTERVAL_S, clock=time.monotonic) -> None:
        self._interval = interval
        self._clock = clock
        self._beats: deque[float] = deque(maxlen=_KEPT)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="program-pulse", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def beat(self) -> None:
        self._beats.append(self._clock())

    def _loop(self) -> None:
        while not self._stop.wait(self._interval):
            self.beat()

    def silence(self, since: float, until: float) -> float | None:
        """Самое долгое молчание между двумя мигами; None — пульс ещё не бился и сказать нечего."""
        beats = list(self._beats)
        if not beats:
            return None
        marks = [since, *(at for at in beats if since < at < until), until]
        return max(after - before for before, after in zip(marks, marks[1:]))


__all__ = ["INTERVAL_S", "Pulse"]
