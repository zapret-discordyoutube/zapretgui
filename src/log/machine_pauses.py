"""Остановки, общие для программы, движка и всего компьютера: кто ещё стоял в те же секунды и не спал ли компьютер.

Отчёты 22.0.1.147–151 (31.12.2026): у четырёх из пяти человек с остановкой движка дольше секунды в те же секунды стояла и сама
программа, а у пятого компьютер просто спал 76 с. Журнал писал об этом отдельными строками, и причину искали в движке.
"""

from __future__ import annotations

import threading
import time

SLEEP_KEPT_S = 30.0
SLEEP_FROM_S = 1.0
NEAR_S = 3.0


def _slept_seconds() -> float | None:
    from platforms.windows.sleep_time import slept_seconds

    return slept_seconds()


class MachinePauses:
    def __init__(self, slept_fn=_slept_seconds, clock=time.monotonic) -> None:
        self._slept_fn, self._clock, self._lock = slept_fn, clock, threading.Lock()
        self._slept_before: float | None = None
        self._sleep = self._program = self._engine = (-1e9, 0.0)  # (когда кончилось, сколько секунд)

    def start(self) -> None:
        """Движок запущен заново: сон до этого к его остановкам не относится."""
        with self._lock:
            self._slept_before, self._sleep = None, (-1e9, 0.0)
        self.look()

    def look(self) -> None:
        """Зовётся часто: сон виден только как прирост между двумя взглядами."""
        try:
            slept = self._slept_fn()
        except Exception:
            slept = None
        with self._lock:
            before, self._slept_before = self._slept_before, slept
            if slept is not None and before is not None and slept - before >= SLEEP_FROM_S:
                self._sleep = (self._clock(), slept - before)

    def slept_during(self, seconds: float) -> float:
        """Сколько спал компьютер, если ожидание в seconds секунд — это сон; иначе 0. Пакет, который ждал весь сон, ждал примерно
        столько же: остановка на 20 с после ночи сна сном не считается."""
        with self._lock:
            ended, length = self._sleep
        alike = length * 2 >= seconds and length <= seconds * 1.5 + 1.0
        return length if seconds >= SLEEP_FROM_S and alike and self._clock() - ended <= SLEEP_KEPT_S else 0.0

    def program_stood(self, seconds: float) -> None:
        with self._lock:
            self._program = (self._clock(), seconds)

    def engine_stood(self, seconds: float) -> None:
        with self._lock:
            now, (ended, length) = self._clock(), self._engine
            # за одну остановку программы движок пишет несколько строк: нужна самая долгая
            self._engine = (now, max(seconds, length) if now - ended <= 2 * NEAR_S else seconds)

    def program_near(self, seconds: float) -> float:
        """Сколько стояла программа в те же секунды, что и движок (0 — не стояла)."""
        return self._near(self._program, seconds)

    def engine_near(self, seconds: float) -> float:
        return self._near(self._engine, seconds)

    def _near(self, pause: tuple[float, float], seconds: float) -> float:
        with self._lock:
            ended, length = pause
        return length if self._clock() - ended <= seconds + NEAR_S else 0.0


PAUSES = MachinePauses()


__all__ = ["MachinePauses", "PAUSES"]
