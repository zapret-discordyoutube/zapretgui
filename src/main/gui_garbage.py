"""Мусор Python собирает только главный поток окна.

Обычная сборка мусора запускается в том потоке, который первым набрал порог новых объектов, — чаще в фоновом. Среди мусора
бывают объекты Qt: страница и её таймеры связаны по кругу любым «lambda: self…». Тогда их разрушает чужой поток, а Qt этого
не допускает: память портится, и программа падает сразу или позже, в случайном месте. Автоотчёты 21–26.12.2026: 183 падения у
75 человек, все шесть, пойманных во время сборки мусора, — в фоновых потоках. Повторяется за секунды: tests/test_gui_garbage.py.

Поэтому своя сборка Python выключена, а по таймеру главного потока делается то же самое. Объекты без круговых ссылок, как и
раньше, исчезают сразу.

Полная сборка обходит все объекты программы, а у скрытой программы их страницы Windows уже отдала другим: 22.0.1.115 делала её
раз в минуту и каждый раз поднимала память с диска. В автоотчётах 26.12.2026 окно стояло от 0,4 до 262 с у 7 человек из 25.
Теперь полная сборка — только когда накопилось много новых объектов (правило самого Python), а всё, что создано при запуске,
один раз замораживается (gc.freeze) и больше не обходится: эти модули, классы и страницы живут до выхода.

До 22.0.1.145 перед заморозкой шла ещё одна полная сборка. У 788 установок с 22.0.1.143 она держала окно в среднем 2 с, у
отдельных людей 13 и 33 с, а находила 6 ненужных объектов из 150 079 (замер настоящей программы 29.12.2026). Её больше нет.
"""

from __future__ import annotations

import gc
import time

from PyQt6.QtCore import QObject, Qt, QTimer

from log.log import log
from reports import features

CHECK_MS = 1000
# Лёгкий шаг смотрит только новые объекты, старые — одна полная сборка (замер 26.12.2026 на 3.13.5 и 3.14.6: после 400
# лёгких шагов из 5000 старых не ушёл ни один). Сколько новых объектов должно пережить лёгкие шаги, чтобы её сделать:
FULL_AFTER_NEW = 200_000
FREEZE_AFTER_S = 60.0  # запуск закончен, запасные страницы построены: оставшееся живёт до выхода
SLOW_MS = 300


class GuiGarbageCollector(QObject):
    def __init__(self, parent: QObject, *, collector=gc, clock=time.perf_counter) -> None:
        super().__init__(parent)
        self._gc = collector
        self._clock = clock
        self._threshold = max(1, int(collector.get_threshold()[0]))
        self._born_at = clock()
        self._frozen = False
        self._survived = 0  # новых объектов, переживших лёгкие шаги после прошлой полной сборки
        self._told_slow = False
        collector.disable()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.VeryCoarseTimer)
        self._timer.setInterval(CHECK_MS)
        self._timer.timeout.connect(self.check)
        self._timer.start()

    def check(self) -> None:
        new = self._gc.get_count()[0]
        if new < self._threshold:
            return
        started = self._clock()
        freeze = not self._frozen and started - self._born_at >= FREEZE_AFTER_S
        full = not freeze and self._survived >= FULL_AFTER_NEW
        gone = self._gc.collect(2 if full else 1)
        if full or freeze:
            self._survived = 0
        else:
            self._survived += max(0, new - gone)
        if freeze:
            self._frozen = True
            self._gc.freeze()
        took_ms = (self._clock() - started) * 1000
        if took_ms < SLOW_MS:
            return
        features.garbage_slow("full" if full else "new", took_ms)
        if not self._told_slow:
            self._told_slow = True
            log(f"Сборка мусора Python держала окно {took_ms:.0f} мс ({'полная' if full else 'новые объекты'})", "INFO")


_collector: GuiGarbageCollector | None = None


def install_gui_garbage_collector(app) -> GuiGarbageCollector:
    """Один раз на программу, из главного потока, сразу после QApplication."""
    global _collector
    if _collector is None:
        _collector = GuiGarbageCollector(app)
    return _collector


__all__ = ["GuiGarbageCollector", "install_gui_garbage_collector"]
