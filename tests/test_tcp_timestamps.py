"""Метки времени TCP включаются перед запуском движка (platforms.windows.tcp_timestamps)."""

from __future__ import annotations

from platforms.windows import tcp_timestamps as ts

SHOW_OFF = "TCP Global Parameters\n----\nRFC 1323 Timestamps                 : disabled\n"
SHOW_ON = SHOW_OFF.replace("disabled", "enabled")


def test_disabled_timestamps_are_enabled_once_per_run(monkeypatch):
    # ZAP-3928-FC25-0688 2026-12-21: tcp_ts strategies broke TLS while Windows sent no timestamps
    calls, shown = [], [SHOW_OFF]
    monkeypatch.setattr(ts, "_done", False)

    def netsh(*args, timeout=10.0):
        calls.append(args)
        if args[0] == "set":
            shown[0] = SHOW_ON
        return shown[0]

    monkeypatch.setattr(ts, "_netsh", netsh)
    logs = []
    assert ts.ensure_enabled(lambda text, level: logs.append(level)) is True
    assert ("set", "global", "timestamps=enabled") in calls and logs == ["INFO"]
    calls.clear()
    assert ts.ensure_enabled() is True and calls == []  # not again in the same run


def test_enabled_timestamps_are_left_alone(monkeypatch):
    calls = []
    monkeypatch.setattr(ts, "_done", False)
    monkeypatch.setattr(ts, "_netsh", lambda *a, **k: calls.append(a) or SHOW_ON)
    assert ts.ensure_enabled() is True
    assert [c[0] for c in calls] == ["show"]


def test_a_russian_netsh_answer_is_understood(monkeypatch):
    monkeypatch.setattr(ts, "_netsh", lambda *a, **k: "Метки времени RFC 1323            : отключено\n")
    assert ts.state() == "disabled"


def test_a_failure_says_what_netsh_answered(monkeypatch):
    # Windows 11 build 26300 (report of 22.0.1.86): "was ?, became ?" named no reason
    monkeypatch.setattr(ts, "_done", False)
    monkeypatch.setattr(ts, "_netsh", lambda *a, **k: "Element not found." if a[0] == "show" else "Access denied.")
    logs = []
    assert ts.ensure_enabled(lambda text, level: logs.append(text)) is False
    assert "Element not found." in logs[0] and "Access denied." in logs[0]
