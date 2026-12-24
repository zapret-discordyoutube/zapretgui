"""Перезапуски оркестратора идут по одному, изменения подряд — одним перезапуском (ZAP-0488 2026-12-22: 40 запусков за
6 минут, два перезапуска разом дали «'NoneType' object has no attribute 'get'» и ложную «ошибку WinDivert»)."""

from __future__ import annotations

import threading
import time

import orchestra.orchestra_runner as module
from orchestra.orchestra_runner import OrchestraRunner


def _runner(monkeypatch):
    monkeypatch.setattr(module, "_RESTART_JOIN_S", 0.15)
    runner = OrchestraRunner.__new__(OrchestraRunner)
    runner._lifecycle = threading.RLock()
    runner._join_lock = threading.Lock()
    runner._pending_lock = threading.Lock()
    runner._pending_changes = []
    runner._restart_batch = None
    runner._stops_waiting = 0
    runner._stopping = False
    runner.running_process = None
    runner.last_start_error = ""
    runner.running = True
    runner.starts = []
    runner.inside = 0
    runner._emit = lambda text: None
    runner.is_running = lambda: runner.running

    def stop():
        runner.running = False
        runner._apply_pending_changes()
        return True

    def start():
        runner.inside += 1
        assert runner.inside == 1, "два запуска разом"
        time.sleep(0.05)
        runner.starts.append(time.monotonic())
        runner._stopping = False
        runner.running = True
        runner.inside -= 1
        return True

    runner._stop, runner._start = stop, start
    return runner


def test_quick_changes_share_one_restart(monkeypatch):
    runner = _runner(monkeypatch)
    done, answers = [], []

    def click(n):
        assert runner.apply_user_change(lambda: done.append(n))
        answers.append(runner.restart_soon())

    threads = []
    for n in range(5):
        threads.append(threading.Thread(target=click, args=(n,)))
        threads[-1].start()
        time.sleep(0.03)
    for thread in threads:
        thread.join(5)
    assert sorted(done) == [0, 1, 2, 3, 4] and answers == [True] * 5
    assert len(runner.starts) == 1


def test_restarts_never_overlap(monkeypatch):
    runner = _runner(monkeypatch)
    threads = [threading.Thread(target=runner.restart) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert len(runner.starts) == 4


def test_a_stop_during_the_wait_wins(monkeypatch):
    runner = _runner(monkeypatch)
    answer = []
    thread = threading.Thread(target=lambda: answer.append(runner.restart_soon()))
    thread.start()
    time.sleep(0.03)
    assert runner.stop()
    thread.join(5)
    assert answer == [False] and not runner.starts and not runner.running


def test_without_an_engine_the_change_is_written_at_once(monkeypatch):
    runner = _runner(monkeypatch)
    runner.running = False
    done = []
    assert runner.apply_user_change(lambda: done.append(1)) is False and done == [1]


def test_an_engine_that_closes_late_is_still_restarted(monkeypatch):
    """22.0.1.90, report c702: winws2 did not close within 5 s, the restart was given up, and the person sat 26 minutes
    without bypass."""
    runner = _runner(monkeypatch)
    runner.running_process = object()
    good_stop, tries = runner._stop, []

    def slow_stop():
        tries.append(1)
        return False if len(tries) == 1 else good_stop()

    runner._stop = slow_stop
    monkeypatch.setattr(module, "wait_process_exit", lambda process, timeout: True)
    assert runner.restart() is True and len(runner.starts) == 1 and len(tries) == 2


def test_an_engine_that_never_closes_works_on_and_is_watched(monkeypatch):
    runner = _runner(monkeypatch)
    runner.running_process = object()
    runner._stop = lambda: False
    monkeypatch.setattr(module, "wait_process_exit", lambda process, timeout: False)
    assert runner.restart() is False and runner.starts == []
    assert runner._stopping is False  # its later exit counts as a failure and starts it again (_engine_died)


def test_two_readers_do_not_trip_over_the_same_table():
    runner = OrchestraRunner.__new__(OrchestraRunner)

    seen = runner._success_seen = {}

    class Pool(str):
        __hash__ = str.__hash__

        def __eq__(self, other):
            seen[("other thread", str(len(seen)), "s", "x")] = 1.0  # written in the middle of the walk
            return str.__eq__(self, other)

    seen[(Pool("tls"), "a.org", "s", "x")] = 1.0
    runner._forget_success({"pool": "tls", "host": "a.org"})
    assert not [key for key in list(seen) if key[1] == "a.org"]
