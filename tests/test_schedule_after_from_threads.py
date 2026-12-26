"""Таймер из фонового потока срабатывает: там нет цикла событий Qt, и раньше он пропадал молча (проверка обновлений на Linux)."""

from __future__ import annotations

import os
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QThread
from PyQt6.QtWidgets import QApplication

from main.post_startup_threading import schedule_after


def test_a_timer_asked_from_a_worker_thread_fires_in_the_window_thread() -> None:
    app = QApplication.instance() or QApplication([])
    fired: list = []
    for _ in range(20):
        worker = threading.Thread(target=lambda: schedule_after(10, lambda: fired.append(QThread.currentThread() is app.thread())))
        worker.start()
        worker.join()
    schedule_after(10, lambda: fired.append(True))
    until = time.monotonic() + 5
    while len(fired) < 21 and time.monotonic() < until:
        app.processEvents()
        time.sleep(0.005)
    assert fired == [True] * 21