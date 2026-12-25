"""Занят ли сейчас компьютер другими программами: мало памяти, диск или процессор в работе.

Страницу «про запас» собирают тогда, когда этого никто не заметит. Но на компьютере с медленным диском и почти занятой
памятью (отчёт 22.0.1.105: 92 % памяти, жёсткий диск занят на 100 %) сборка одной страницы останавливала окно на 6–11 с,
и так шесть раз подряд, хотя этих страниц человек не открывал. Пока компьютер занят, такая сборка ждёт; откроет человек
страницу сам — она соберётся сразу, как всегда.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from log import pause_facts

CPU_BUSY_PERCENT = 80.0
DISK_BUSY_PERCENT = 50.0
MEMORY_BUSY_PERCENT = 85
# За более короткое время доля занятости случайна, замер старше этого рассказывает о прошлом.
MIN_SPAN_S = 0.8
MAX_SPAN_S = 15.0


class ComputerPressure:
    """Зовётся перед сборкой; сравнивает счётчики с прошлым вызовом. Нет прошлого — «занят»: ответ будет через секунду."""

    def __init__(self, *, read: Callable = pause_facts.read, clock: Callable[[], float] = time.monotonic) -> None:
        self._read = read
        self._clock = clock
        self._before = None
        self._before_at = 0.0

    def __call__(self) -> bool:
        now, reading = self._clock(), self._read()
        if reading.system_total is None and reading.disk_clock is None:
            return False  # система не говорит: собираем как раньше
        if reading.memory_percent is not None and reading.memory_percent >= MEMORY_BUSY_PERCENT:
            self._before, self._before_at = reading, now
            return True
        before, span = self._before, now - self._before_at
        if before is not None and span < MIN_SPAN_S:
            return True
        self._before, self._before_at = reading, now
        if before is None or span > MAX_SPAN_S:
            return True
        cpu, disk = pause_facts.busy_percents(before, reading)
        return (cpu or 0.0) >= CPU_BUSY_PERCENT or (disk or 0.0) >= DISK_BUSY_PERCENT


__all__ = ["CPU_BUSY_PERCENT", "ComputerPressure", "DISK_BUSY_PERCENT", "MEMORY_BUSY_PERCENT"]
