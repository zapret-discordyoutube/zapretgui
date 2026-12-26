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
        self.count, self.collected, self.enabled = 0, [], True

    def get_threshold(self):
        return (2000, 10, 10)

    def get_count(self):
        return (self.count, 0, 0)

    def disable(self):
        self.enabled = False

    def collect(self, generation):
        self.collected.append(generation)


def _collector(monkeypatch, *, shown=False):
    from PyQt6.QtCore import QObject
    from PyQt6.QtWidgets import QApplication

    import core.runtime.presence as presence
    from main.gui_garbage import GuiGarbageCollector

    QApplication.instance() or QApplication([])
    monkeypatch.setattr(presence, "window_shown", lambda: shown)
    fake, parent, clock = _Gc(), QObject(), [1000.0]
    made = GuiGarbageCollector(parent, collector=fake, clock=lambda: clock[0])
    made._test_parent = parent
    return made, fake, clock


def test_nothing_is_done_below_the_threshold(monkeypatch):
    made, fake, _clock = _collector(monkeypatch)
    assert not fake.enabled
    fake.count = 1999
    made.check()
    assert fake.collected == []
    fake.count = 2000
    made.check()
    assert fake.collected == [1]


def test_old_objects_get_a_full_collection_more_seldom_with_an_open_window(monkeypatch):
    # Python 3.13.5 and 3.14.6: light steps alone never free an old object, the memory would only grow
    from main.gui_garbage import FULL_HIDDEN_S, FULL_SHOWN_S

    for shown, pause in ((False, FULL_HIDDEN_S), (True, FULL_SHOWN_S)):
        made, fake, clock = _collector(monkeypatch, shown=shown)
        fake.count = 5000
        for _ in range(int(pause) * 2):
            clock[0] += 1
            made.check()
        assert fake.collected.count(2) == 2 and fake.collected.index(2) == int(pause) - 1


def test_old_garbage_really_goes(monkeypatch):
    import gc
    import weakref

    from main import gui_garbage

    class Node:
        pass

    made, _fake, clock = _collector(monkeypatch)
    made._gc = gc
    node = Node()
    node.me = node
    gc.collect()
    gone = weakref.ref(node)
    del node
    monkeypatch.setattr(made, "_threshold", 0)
    made.check()
    assert gone() is not None
    clock[0] += gui_garbage.FULL_HIDDEN_S
    made.check()
    assert gone() is None


def test_the_program_installs_it_with_the_application():
    import inspect

    from main import qt_runtime

    assert "install_gui_garbage_collector(app)" in inspect.getsource(qt_runtime.ensure_qt_runtime)
