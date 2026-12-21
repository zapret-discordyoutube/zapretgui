"""Windows ещё держит фильтры прошлого запуска: оркестратор повторяет запуск сам (автоотчёты 2026-12-22)."""

from __future__ import annotations

import threading

from orchestra import orchestra_runner as module
from orchestra.orchestra_runner import OrchestraRunner


def _runner(monkeypatch, outcomes):
    monkeypatch.setattr(module, "_DRIVER_BUSY_PAUSES_S", (0.01, 0.01, 0.01))
    lines = []
    monkeypatch.setattr(module, "log", lambda text, level="INFO": lines.append((level, text)))
    runner = OrchestraRunner.__new__(OrchestraRunner)
    runner._lifecycle = threading.RLock()
    runner._stopping = False
    runner._stops_waiting = 0
    runner.tries = 0

    def _start():
        outcome = outcomes[min(runner.tries, len(outcomes) - 1)]
        runner.tries += 1
        if outcome == "busy" and runner._may_retry_start:
            runner._driver_busy = True
            return False
        if outcome == "stop":
            runner._driver_busy = True
            runner._stopping = True
            return False
        return outcome == "ok"

    runner._start = _start
    return runner, lines


def test_a_busy_driver_is_waited_for(monkeypatch):
    runner, lines = _runner(monkeypatch, ["busy", "busy", "ok"])
    assert runner.start() is True and runner.tries == 3
    assert not [text for level, text in lines if level == "ERROR"]
    assert "с попытки 3" in lines[-1][1]


def test_the_last_try_reports_the_error_and_other_errors_are_not_repeated(monkeypatch):
    runner, _lines = _runner(monkeypatch, ["busy"])
    assert runner.start() is False and runner.tries == 4 and runner._may_retry_start is False
    runner, _lines = _runner(monkeypatch, ["broken config"])
    assert runner.start() is False and runner.tries == 1


def test_a_stop_during_the_wait_ends_the_retries(monkeypatch):
    runner, _lines = _runner(monkeypatch, ["stop", "ok"])
    assert runner.start() is False and runner.tries == 1


def test_only_the_leftovers_of_the_last_run_count_as_a_busy_driver():
    assert module._driver_still_busy(2150760458, [])
    assert module._driver_still_busy(-2144206838, [])  # the same code as a signed number
    assert module._driver_still_busy(1, ["windivert: error opening filter: The object is referenced by other objects so cannot be deleted."])
    assert not module._driver_still_busy(87, ["windivert: error opening filter: The parameter is incorrect."])


def test_the_whole_start_waits_for_the_driver_without_a_red_error(monkeypatch, tmp_path):
    """The real start() with an engine that twice closes with 0x8032000A, as in the users' logs, and then works."""
    import io
    import subprocess

    import reports.public as public
    from winws_runtime.runtime import system_ops

    class Engine:
        def __init__(self, busy):
            self.code, self.pid = (2150760458 if busy else None), 77
            text = "windivert: error opening filter: The object is referenced by other objects so cannot be deleted.\n"
            self.stdout = io.StringIO(text if busy else module._ENGINE_READY_MARKER + "\n")

        def poll(self):
            return self.code

        def wait(self, timeout=None):
            if self.code is None:
                raise subprocess.TimeoutExpired("winws2", timeout or 0)
            return self.code

    engines = [Engine(True), Engine(True), Engine(False)]
    started, uploads, lines = [], [], []
    monkeypatch.setattr(module, "_DRIVER_BUSY_PAUSES_S", (0.01, 0.01, 0.01))
    monkeypatch.setattr(module, "log", lambda text, level="INFO": lines.append((level, text)))
    monkeypatch.setattr(module, "_drop_expired_fallbacks", lambda *a: None)
    monkeypatch.setattr(module.subprocess, "Popen", lambda *a, **k: started.append(1) or engines[len(started) - 1])
    monkeypatch.setattr(system_ops, "ensure_tcp_timestamps_runtime", lambda: None)
    monkeypatch.setattr(public, "request_log_upload", lambda trigger, summary=None: uploads.append(trigger))
    runner = OrchestraRunner(zapret_path=str(tmp_path))
    for name in ("_watch_closed", "_create_startup_info", "_report_hosts_sinks", "_read_events"):
        monkeypatch.setattr(runner, name, lambda: None)
    monkeypatch.setattr(runner, "prepare", lambda: True)
    monkeypatch.setattr(runner, "_start_unanswered_watch", lambda process: None)
    monkeypatch.setattr(runner, "_write_runtime_config", lambda: str(tmp_path / "orchestra.runtime.txt"))
    monkeypatch.setattr(runner, "_engine_died", lambda process: None)

    assert runner.start() is True
    assert len(started) == 3 and uploads == []
    assert not [text for level, text in lines if level in ("ERROR", "WARNING")], lines
    assert any("с попытки 3" in text for _level, text in lines)
