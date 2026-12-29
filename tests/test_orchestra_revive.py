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
    runner._lifecycle = threading.RLock()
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
    assert any("закрыла другая программа" in line for line in runner.emitted)


def test_an_engine_that_told_an_error_before_it_closed(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    runner = _runner()
    runner._recent_output_lines = ["Loaded 14 hosts from x.txt", "(nonfatal) cannot apply dupsid tls mod.", "windivert: recv failed. errno 5"]
    process = _Proc()
    runner.running_process = process
    runner._engine_died(process)
    assert runner.started.wait(2)
    assert any("закрылся сам" in line and "recv failed" in line for line in runner.emitted)


def test_another_copy_of_the_program_is_named(monkeypatch):
    # ZAP-07CE 2026-12-26: "closed by itself (23120)" three times, and it was the second copy of Zapret that closed it
    import orchestra.orchestra_runner as module
    from log.problem_types import classify
    from winws_runtime.engine.process_control import ENGINE_KILL_EXIT_CODE

    reports = []
    monkeypatch.setattr(module, "_send_engine_report", lambda *args: reports.append(args))
    monkeypatch.setattr(time, "sleep", lambda s: None)
    runner = _runner()
    process = _Proc(ENGINE_KILL_EXIT_CODE)
    runner.running_process = process
    runner._engine_died(process)
    assert runner.started.wait(2) and not reports
    line = next(line for line in runner.emitted if "другая копия Zapret" in line)
    assert classify("warning", line).type == "core.exit"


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


def _watch_reports(monkeypatch):
    import reports.public as public

    sent = []
    monkeypatch.setattr(public, "request_log_upload", lambda trigger, summary=None: sent.append(trigger))
    return sent


def test_windows_ending_the_session_is_not_a_death(monkeypatch):
    # автоотчёты 2026-12-21: три журнала «движок закрылся сам», у всех строкой выше «Windows завершает сеанс»
    import utils.session_end as session_end

    monkeypatch.setattr(time, "sleep", lambda s: None)
    monkeypatch.setattr(session_end, "_ending", threading.Event())
    sent = _watch_reports(monkeypatch)
    session_end.mark_ending()
    runner = _runner()
    process = _Proc(code=session_end.TERMINATED_BY_SYSTEM)
    runner.running_process = process
    runner._engine_died(process)
    assert not runner.started.wait(0.2)
    assert sent == [] and not any("закрылся сам" in line for line in runner.emitted)


def test_windows_closes_the_engine_a_moment_before_it_says_the_session_ends(monkeypatch):
    # 22.0.1.103–108: every switch-off of a computer was a warning «закрыла система или другая программа»
    import utils.session_end as session_end

    monkeypatch.setattr(session_end, "_ending", threading.Event())
    runner = _runner()
    process = _Proc(code=session_end.TERMINATED_BY_SYSTEM)
    runner.running_process = process
    threading.Timer(0.2, session_end.mark_ending).start()
    runner._engine_died(process)
    assert not runner.started.is_set() and not any("закрыла" in line for line in runner.emitted)


def test_closed_by_the_system_is_restarted_without_a_report(monkeypatch):
    import utils.session_end as session_end

    import orchestra.orchestra_runner as orchestra_runner

    monkeypatch.setattr(orchestra_runner, "_SESSION_END_WAIT_S", 0.05)

    monkeypatch.setattr(time, "sleep", lambda s: None)
    monkeypatch.setattr(session_end, "_ending", threading.Event())
    sent = _watch_reports(monkeypatch)
    runner = _runner()
    process = _Proc(code=session_end.TERMINATED_BY_SYSTEM)
    runner.running_process = process
    runner._engine_died(process)
    assert runner.started.wait(2)
    assert sent == [] and any("закрыла система" in line for line in runner.emitted)


def test_the_reader_of_the_last_start_ends_even_when_the_next_start_did_not_wait_for_it(monkeypatch, tmp_path):
    """A busy disk held the reader longer than _stop_readers waits: the next start gave it a cleared event, and two readers wrote
    every line of the journal twice."""
    import threading

    import orchestra.orchestra_runner as module

    runner = module.OrchestraRunner.__new__(module.OrchestraRunner)
    held, go = threading.Event(), threading.Event()
    runner.events_path = str(tmp_path / "events.jsonl")
    runner.running_process = None
    runner.stop_event = threading.Event()
    runner._write_picture = lambda **_kw: None
    runner._write_session_log = lambda _line: None

    def flush(close=False):
        held.set()
        go.wait(5)

    runner._flush_session_log = flush
    monkeypatch.setattr(module, "_EVENTS_POLL_SEC", 0.01)
    monkeypatch.setattr(module, "_READER_JOIN_TIMEOUT_SEC", 0.05)
    reader = runner.events_thread = threading.Thread(target=runner._read_events, daemon=True)
    runner.output_thread = None
    reader.start()
    assert held.wait(5)
    runner._stop_readers()  # gives up waiting
    assert reader.is_alive()
    runner.stop_event = threading.Event()  # what _start does
    go.set()
    reader.join(5)
    assert not reader.is_alive()
