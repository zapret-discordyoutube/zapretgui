"""Толпа потоков у замка Python не занимает весь компьютер (отчёты 2026-12-24: 612 остановок у 142 человек)."""

from __future__ import annotations

import sys
import threading

import pytest

from ui import gui_thread_priority as priority
from ui import python_lock_crowd as crowd


class _Bench:
    """Часы, процессор и ожидание замка — числами."""

    def __init__(self, cores=4):
        self.now = self.cpu = 0.0
        self.wait_s, self.used = 0.0, 0.1
        self.crowded, self.lines = [], []
        self.guard = crowd.CrowdGuard(log=self.lines.append, wait=lambda: self.wait_s, cpu=lambda: self.cpu,
                                      clock=lambda: self.now, set_crowded=self.crowded.append,
                                      places=lambda: "fetch.py:_opener ×14", cores=cores)

    def run(self, seconds, *, wait, used):
        self.wait_s = wait
        for _ in range(int(seconds / crowd.TICK_S)):
            self.now += crowd.TICK_S
            self.cpu += used * crowd.TICK_S
            self.guard.step()


def test_a_crowd_puts_waiting_threads_to_sleep_and_the_log_names_it():
    bench = _Bench()
    bench.run(2, wait=0.0001, used=0.3)
    assert bench.crowded == [] and bench.lines == []
    bench.run(1, wait=0.387, used=3.9)
    assert bench.crowded == [True]
    assert "387 мс" in bench.lines[0] and "3.9 ядра из 4" in bench.lines[0] and "fetch.py:_opener ×14" in bench.lines[0]


def test_the_short_interval_returns_and_the_end_is_written_once():
    bench = _Bench()
    bench.run(1, wait=0.387, used=3.9)
    bench.run(30, wait=0.0001, used=0.2)
    assert bench.crowded == [True, False]
    assert len(bench.lines) == 2 and "разошлась" in bench.lines[1]


def test_a_long_crowd_is_one_line_and_is_retried_less_and_less_often():
    bench = _Bench()
    bench.run(60, wait=0.387, used=3.9)
    assert len(bench.lines) == 1
    # 3 + 6 + 12 + 12 + … секунд покоя: за минуту не больше семи попыток
    assert 4 <= bench.crowded.count(True) <= 7


def test_a_busy_computer_or_a_plain_busy_thread_is_not_a_crowd():
    bench = _Bench()
    bench.run(10, wait=0.05, used=1.0)      # процессор заняли другие программы
    bench.run(10, wait=0.0004, used=3.9)    # потоки считают на Python: окно получает замок сразу
    assert bench.crowded == [] and bench.lines == []


def test_waits_that_come_in_bursts_are_noticed_within_seconds():
    """win10, 8 потоков: замок то сразу, то через полсекунды; первый вариант сторожа заметил толпу только через 22 с."""
    bench = _Bench()
    waits = iter(([0.0005] * 7 + [0.5]) * 50)
    bench.guard._wait = lambda: next(waits)
    bench.run(2, wait=0, used=3.9)
    assert bench.crowded[:1] == [True]


def test_one_long_wait_is_enough_and_no_more_time_is_lost():
    bench = _Bench()
    asked = []
    bench.guard._wait = lambda: asked.append(1) or 1.1
    bench.run(0.5, wait=0, used=3.9)
    assert bench.crowded == [True] and len(asked) == 1
    late = _Bench()
    late.guard._wait = lambda: pytest.fail("сторож уже опоздал на секунду")
    late.now, late.cpu = 1.5, 5.8
    late.guard.step(late=1.0)
    assert late.crowded == [True]


def test_two_cores_are_enough_to_notice():
    bench = _Bench(cores=2)
    bench.run(1, wait=0.2, used=1.7)
    assert bench.crowded == [True]


def test_a_hidden_window_ends_the_watch():
    bench = _Bench()
    bench.run(1, wait=0.387, used=3.9)
    bench.guard.rest()
    assert bench.crowded == [True, False]


@pytest.fixture
def interval():
    before = sys.getswitchinterval()
    yield
    priority.set_lock_crowded(False)
    priority.set_gui_gil_priority(False)
    sys.setswitchinterval(before)


def test_the_crowd_and_the_window_agree_about_the_interval(interval):
    short, usual = priority.GUI_GIL_SWITCH_INTERVAL_SEC, priority.BACKGROUND_GIL_SWITCH_INTERVAL_SEC
    seen = []
    for step in (lambda: priority.set_gui_gil_priority(True), lambda: priority.set_lock_crowded(True),
                 lambda: priority.set_gui_gil_priority(True), lambda: priority.set_lock_crowded(False),
                 lambda: priority.set_lock_crowded(True), lambda: priority.set_gui_gil_priority(False),
                 lambda: priority.set_lock_crowded(False)):
        step()
        seen.append(sys.getswitchinterval())
    # спрятанному окну короткий интервал не возвращается, когда толпа разошлась
    assert seen == pytest.approx([short, usual, usual, short, usual, usual, usual])


def test_places_name_the_program_code_not_the_library(tmp_path):
    ready, stop = threading.Event(), threading.Event()
    source = "def _opener(ready, stop):\n    ready.set()\n    while not stop.is_set():\n        pass\n"
    space: dict = {}
    exec(compile(source, "zapret_update/fetch.py", "exec"), space)
    thread = threading.Thread(target=space["_opener"], args=(ready, stop), daemon=True)
    thread.start()
    try:
        assert ready.wait(5)
        found = ""
        for _ in range(50):
            found = crowd.busy_places()
            if "fetch.py:_opener" in found:
                break
        assert "fetch.py:_opener" in found
    finally:
        stop.set()
        thread.join(5)
    assert crowd._library("ssl.py") and crowd._library("requests\\adapters.py")
    assert not crowd._library("dns\\doh_lookup.py")


def test_the_guard_lives_when_windows_has_no_timer_to_give(monkeypatch):
    """Отчёт 1.01.2027: time.sleep ответил WinError 1450, поток сторожа упал и больше никого не сторожил."""
    def no_resources(_seconds):
        raise OSError(1450, "Недостаточно системных ресурсов")

    steps = []

    class Guard:
        def __init__(self, **_kwargs):
            pass

        def step(self, _late):
            steps.append(1)
            if len(steps) == 3:
                raise SystemExit

    monkeypatch.setattr(crowd.time, "sleep", no_resources)
    monkeypatch.setattr(crowd, "CrowdGuard", Guard)
    monkeypatch.setattr(crowd, "TICK_S", 0.01)
    monkeypatch.setattr(crowd, "window_wants_priority", threading.Event())
    crowd.window_wants_priority.set()
    with pytest.raises(SystemExit):
        crowd._loop()
    assert len(steps) == 3


def test_startup_starts_the_guard():
    import inspect

    from main import qt_runtime

    assert "start_crowd_guard()" in inspect.getsource(qt_runtime.apply_gui_gil_switch_interval)
