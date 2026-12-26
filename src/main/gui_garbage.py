"""Мусор Python собирает только главный поток окна.

Обычная сборка мусора запускается в том потоке, который первым набрал порог новых объектов, — чаще в фоновом. Среди мусора
бывают объекты Qt: страница и её таймеры связаны по кругу любым «lambda: self…». Тогда их разрушает чужой поток, а Qt этого
не допускает: память портится, и программа падает сразу или позже, в случайном месте. Автоотчёты 21–26.12.2026: 183 падения у
75 человек, все шесть, пойманных во время сборки мусора, — в фоновых потоках. Повторяется за секунды: tests/test_gui_garbage.py.

Поэтому своя сборка Python выключена, а по таймеру главного потока делается то же самое. Объекты без круговых ссылок, как и
раньше, исчезают сразу.
"""

from __future__ import annotations

import gc
import time

from PyQt6.QtCore import QObject, Qt, QTimer

from log.log import log

CHECK_MS = 1000
# Лёгкий шаг смотрит только новые объекты, старые — одна полная сборка (замер 26.12.2026 на 3.13.5 и 3.14.6: после 400
# лёгких шагов из 5000 старых не ушёл ни один). Полная держит окно десятки миллисекунд, поэтому при открытом окне она реже.
FULL_HIDDEN_S = 60.0
FULL_SHOWN_S = 300.0
SLOW_MS = 300


class GuiGarbageCollector(QObject):
    def __init__(self, parent: QObject, *, collector=gc, clock=time.perf_counter) -> None:
        super().__init__(parent)
        self._gc = collector
        self._clock = clock
        self._threshold = max(1, int(collector.get_threshold()[0]))
        self._full_at = clock()
        self._told_slow = False
        collector.disable()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.VeryCoarseTimer)
        self._timer.setInterval(CHECK_MS)
        self._timer.timeout.connect(self.check)
        self._timer.start()

    def check(self) -> None:
        if self._gc.get_count()[0] < self._threshold:
            return
        started = self._clock()
        full = self._full_is_due(started)
        self._gc.collect(2 if full else 1)
        ended = self._clock()
        if full:
            self._full_at = ended
        took_ms = (ended - started) * 1000
        if took_ms >= SLOW_MS and not self._told_slow:
            self._told_slow = True
            log(f"Сборка мусора Python держала окно {took_ms:.0f} мс ({'полная' if full else 'новые объекты'})", "INFO")

    def _full_is_due(self, now: float) -> bool:
        waited = now - self._full_at
        if waited < FULL_HIDDEN_S:
            return False
        from core.runtime.presence import window_shown

        return waited >= FULL_SHOWN_S or not window_shown()


_collector: GuiGarbageCollector | None = None


def install_gui_garbage_collector(app) -> GuiGarbageCollector:
    """Один раз на программу, из главного потока, сразу после QApplication."""
    global _collector
    if _collector is None:
        _collector = GuiGarbageCollector(app)
    return _collector


__all__ = ["GuiGarbageCollector", "install_gui_garbage_collector"]
