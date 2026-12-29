"""Garbage with Qt objects in it is collected by the window's thread only (main.gui_garbage).

Without it the program below dies with an access violation within seconds (Linux 3.13 and Windows 3.14, 2026-12-26): a
background thread that only makes lists starts the collection and destroys a page with its timers.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"

PROGRAM = '''
import gc, os, sys, threading, time
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

app = QApplication([])
if sys.argv[1] == "ours":
    from main.gui_garbage import install_gui_garbage_collector
    install_gui_garbage_collector(app)._timer.setInterval(100)
where = set()
gc.callbacks.append(lambda phase, info: where.add(threading.current_thread() is threading.main_thread()))


class Twinkle(QLabel):
    def __init__(self):
        super().__init__("x")
        self.timer = QTimer(self)
        self.timer.timeout.connect(lambda: self.setText("y"))
        self.timer.start(1)


class Page(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        self.kids = [Twinkle() for _ in range(12)]
        self.me = self
        for kid in self.kids:
            layout.addWidget(kid)


def busy():
    while True:
        rows = [[i] for i in range(300)]
        for row in rows:
            row.append(rows)
        time.sleep(0.001)


for _ in range(2):
    threading.Thread(target=busy, daemon=True).start()
started, built = time.time(), 0


def build():
    global built
    page = Page()
    page.show()
    app.processEvents()
    page.hide()
    built += 1
    if time.time() - started > float(sys.argv[2]):
        app.quit()


timer = QTimer()
timer.timeout.connect(build)
timer.start(2)
app.exec()
print("built", built, "collected by the window only", where == {True}, flush=True)
os._exit(0)
'''


def test_pages_survive_busy_background_threads():
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=str(SRC))
    done = subprocess.run([sys.executable, "-c", PROGRAM, "ours", "3"], env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr[-2000:]
    assert "collected by the window only True" in done.stdout, done.stdout


class _Gc:
    def __init__(self):
        self.count, self.collected, self.enabled, self.gone, self.frozen = 0, [], True, 0, 0

    def get_threshold(self):
        return (2000, 10, 10)

    def get_count(self):
        return (self.count, 0, 0)

    def disable(self):
        self.enabled = False

    def freeze(self):
        self.frozen += 1

    def collect(self, generation):
        self.collected.append(generation)
        return self.gone


def _collector():
    from PyQt6.QtCore import QObject
    from PyQt6.QtWidgets import QApplication

    from main.gui_garbage import GuiGarbageCollector

    QApplication.instance() or QApplication([])
    fake, parent, clock = _Gc(), QObject(), [1000.0]
    made = GuiGarbageCollector(parent, collector=fake, clock=lambda: clock[0])
    made._test_parent = parent
    return made, fake, clock


def test_nothing_is_done_below_the_threshold():
    made, fake, _clock = _collector()
    assert not fake.enabled
    fake.count = 1999
    made.check()
    assert fake.collected == []
    fake.count = 2000
    made.check()
    assert fake.collected == [1]


def test_a_day_in_the_tray_gets_no_full_collection():
    # 22.0.1.115 walked over every object once a minute: Windows had taken their pages, and the program stood for up to 262 s
    made, fake, clock = _collector()
    fake.count = fake.gone = 3000  # the background work leaves only garbage that light steps take
    for _ in range(24 * 60):
        clock[0] += 60
        made.check()
    # nor one before the freeze: 788 installs of 22.0.1.143 stood for 2 s on average, and it found 6 objects of 150 079
    assert 2 not in fake.collected
    assert fake.frozen == 1, "what the start has made is never walked over again"


def test_the_start_itself_is_not_held_by_a_full_collection():
    from main.gui_garbage import FREEZE_AFTER_S

    made, fake, clock = _collector()
    fake.count = 2500
    for _ in range(int(FREEZE_AFTER_S) - 1):
        clock[0] += 1
        made.check()
    assert fake.collected and 2 not in fake.collected and not fake.frozen


def test_many_new_objects_bring_a_full_collection():
    from main.gui_garbage import FREEZE_AFTER_S, FULL_AFTER_NEW

    made, fake, clock = _collector()
    clock[0] += FREEZE_AFTER_S
    fake.count = 10_000
    made.check()
    steps = FULL_AFTER_NEW // 10_000
    for _ in range(2 * (steps + 1)):
        clock[0] += 1
        made.check()
    assert fake.collected.count(2) == 2 and fake.frozen == 1


def test_a_slow_collection_is_counted_in_the_reports(monkeypatch):
    from main import gui_garbage

    told = []
    monkeypatch.setattr(gui_garbage.features, "_submit", lambda *a, **k: told.append((a, k)))
    made, fake, clock = _collector()
    fake.count = 5000
    fake.collect = lambda generation: clock.__setitem__(0, clock[0] + 0.5) or 0
    made.check()
    made.check()
    assert told == [(("ui", "garbage", "new"), {"ms": 500.0})] * 2


def test_old_garbage_really_goes():
    import gc
    import weakref

    from main import gui_garbage

    class Node:
        pass

    made, _fake, clock = _collector()
    made._gc, made._threshold, made._frozen = gc, 0, True
    node = Node()
    node.me = node
    gc.collect()
    gone = weakref.ref(node)
    del node
    made.check()
    assert gone() is not None
    made._survived = gui_garbage.FULL_AFTER_NEW
    made.check()
    assert gone() is None


def test_a_frozen_thread_is_still_found_at_the_exit():
    import gc

    from PyQt6.QtCore import QThread
    from PyQt6.QtWidgets import QApplication

    from main.process_exit import running_qt_threads

    QApplication.instance() or QApplication([])
    thread = QThread()
    thread.start()
    gc.freeze()
    try:
        assert thread in running_qt_threads()
    finally:
        gc.unfreeze()
        thread.quit()
        assert thread.wait(5000)


def test_the_program_installs_it_with_the_application():
    import inspect

    from main import qt_runtime

    assert "install_gui_garbage_collector(app)" in inspect.getsource(qt_runtime.ensure_qt_runtime)
