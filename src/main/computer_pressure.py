"""Занят ли сейчас компьютер другими программами: мало памяти, диск или процессор в работе.

Страницу «про запас» собирают тогда, когда этого никто не заметит. Но на компьютере с медленным диском и почти занятой
памятью (отчёт 22.0.1.105: 92 % памяти, жёсткий диск занят на 100 %) сборка одной страницы останавливала окно на 6–11 с,
и так шесть раз подряд, хотя этих страниц человек не открывал. Пока компьютер занят, такая сборка ждёт; откроет человек
страницу сам — она соберётся сразу, как всегда.

Одного спокойного замера мало: у программы, которая как раз запускается, бывает тихая секунда между двумя рывками (отчёты
22.0.1.122: сборка начиналась в такую секунду, и окно стояло 3–4 с при процессоре, занятом на 84–95 %). Поэтому спокойных
замеров нужно несколько подряд.

Сами показания снимает фоновый поток сторожа окна (log.pause_facts.read), здесь берутся готовые. До 22.0.1.143 их снимал поток
окна, и на занятом диске вопрос о диске сам ждал диск: в отчётах 22.0.1.140–143 окно стояло на нём до 50 с.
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
# Сторож смотрит дважды в секунду. Показания старше этого значат, что фоновому потоку не дают работать.
STALE_AFTER_S = 3.0
CALM_LOOKS = 3


class ComputerPressure:
    """Зовётся перед сборкой; сравнивает счётчики с прошлым вызовом. Нет прошлого — «занят»: ответ будет через CALM_LOOKS замеров."""

    def __init__(self, *, latest: Callable = pause_facts.latest, clock: Callable[[], float] = time.monotonic) -> None:
        self._latest = latest
        self._clock = clock
        self._before = None
        self._before_at = 0.0
        self._calm = 0

    def __call__(self) -> bool:
        looked = self._latest()
        if looked is None:
            return False  # показаний никто не снимает: собираем как раньше
        now, reading = looked
        if reading.system_total is None and reading.disk_clock is None:
            return False  # система не говорит: собираем как раньше
        if self._clock() - now > STALE_AFTER_S:
            self._calm = 0
            return True
        if reading.memory_percent is not None and reading.memory_percent >= MEMORY_BUSY_PERCENT:
            self._before, self._before_at, self._calm = reading, now, 0
            return True
        before, span = self._before, now - self._before_at
        if before is not None and span < MIN_SPAN_S:
            return True
        self._before, self._before_at = reading, now
        if before is None or span > MAX_SPAN_S:
            self._calm = 0
            return True
        cpu, disk = pause_facts.busy_percents(before, reading)
        busy = (cpu or 0.0) >= CPU_BUSY_PERCENT or (disk or 0.0) >= DISK_BUSY_PERCENT
        self._calm = 0 if busy else self._calm + 1
        return self._calm < CALM_LOOKS


__all__ = ["CALM_LOOKS", "CPU_BUSY_PERCENT", "ComputerPressure", "DISK_BUSY_PERCENT", "MEMORY_BUSY_PERCENT"]
