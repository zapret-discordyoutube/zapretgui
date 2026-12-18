"""Движок, закрывшийся сам, запускается снова (владелец 2026-12-19: winws2 закрыли в 01:51, программа не заметила)."""

from __future__ import annotations

import threading
import time

from orchestra.orchestra_runner import OrchestraRunner


class _Proc:
    def __init__(self, code=1):
        self.code = code
        self.pid = 7

    def wait(self, timeout=None):
        return self.code

    def poll(self):
        return self.code


def _runner():
    runner = OrchestraRunner.__new__(OrchestraRunner)
    runner.stop_event = threading.Event()
    runner.events_thread = None
    runner.emitted = []
    runner._emit = runner.emitted.append
    runner.started = threading.Event()
    runner.last_start_error = ""

    def start():
        runner.started.set()
        return True

    runner.start = start
    return runner


def test_an_engine_that_closed_by_itself_is_started_again(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    runner = _runner()
    process = _Proc()
    runner.running_process = process
    runner._engine_died(process)
    assert runner.started.wait(2)
    assert any("закрылся сам" in line for line in runner.emitted)


def test_a_stop_by_the_user_is_not_a_death(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    runner = _runner()
    process = _Proc()
    runner.running_process = process
    runner._stopping = True
    runner._engine_died(process)
    assert not runner.started.wait(0.2)


def test_an_engine_that_keeps_closing_is_not_restarted_in_a_loop(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    runner = _runner()
    now = time.monotonic()
    runner._revived_at = [now, now, now]
    process = _Proc()
    runner.running_process = process
    runner._engine_died(process)
    assert not runner.started.wait(0.2)
    assert any("снова и снова" in line for line in runner.emitted)
