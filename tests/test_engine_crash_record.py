"""Падение движка: в журнал попадает запись Windows с именем упавшего модуля, отчёт уходит после неё."""

from __future__ import annotations

import reports.public as public
from orchestra import orchestra_runner
from utils import windows_event_log
from winws_runtime.health import engine_crash

RECORD = "Faulting application name: winws2.exe, version: 0.0.0.0\r\nFaulting module name: overlay64.dll\r\nException code: 0xc0000005"


def _capture(monkeypatch, answers):
    seen = []
    monkeypatch.setattr(engine_crash, "_PAUSE_S", 0.0)
    monkeypatch.setattr(engine_crash, "_WAIT_S", 0.05)
    monkeypatch.setattr(windows_event_log, "get_recent_application_error_messages", lambda **k: answers.pop(0) if answers else [])
    monkeypatch.setattr(engine_crash, "log", lambda text, level="INFO": seen.append(text))
    monkeypatch.setattr(public, "request_log_upload", lambda trigger, summary=None: seen.append((trigger, summary)))
    return seen


def test_the_record_is_logged_before_the_report(monkeypatch):
    seen = _capture(monkeypatch, [[], [RECORD]])
    engine_crash.report_engine_crash("winws2.exe", 3221225477, {"exit_code": 3221225477}).join(5)
    assert "0xC0000005" in seen[0] and "overlay64.dll" in seen[0] and "\n" not in seen[0]
    assert seen[1] == ("engine", {"exit_code": 3221225477})


def test_the_report_goes_out_without_a_record_too(monkeypatch):
    monkeypatch.setattr(engine_crash, "crash_record", lambda name: "")
    seen = _capture(monkeypatch, [])
    engine_crash.report_engine_crash("winws2.exe", -1073741819, {}).join(5)
    assert "не появилась" in seen[0] and seen[1][0] == "engine"


def test_an_ordinary_exit_is_reported_at_once(monkeypatch):
    seen = _capture(monkeypatch, [])
    orchestra_runner._send_engine_report(1, {"exit_code": 1})
    assert seen == [("engine", {"exit_code": 1})]
    assert not engine_crash.is_crash_code(1) and not engine_crash.is_crash_code(2150760458)
    assert engine_crash.is_crash_code(3221225477) and engine_crash.is_crash_code(-1073741819)
    assert not engine_crash.is_crash_code(4294967295) and not engine_crash.is_crash_code(-1)  # closed by another program
