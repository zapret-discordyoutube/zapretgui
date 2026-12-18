"""После запуска обхода закрываются соединения браузеров, открытые без него (владелец 2026-12-18, Kick)."""

from __future__ import annotations

import socket

from winws_runtime.runtime.stale_connections import reset_browser_connections


def _row(state, rport, pid):
    return (state, 0x0100007F, socket.htons(50000), 0x01020304, socket.htons(rport), pid)


def test_only_established_browser_connections_to_443_are_closed():
    closed = []
    rows = [_row(5, 443, 10), _row(5, 443, 20), _row(5, 80, 10), _row(2, 443, 10), _row(5, 443, 30)]
    names = {10: "chrome.exe", 20: "svchost.exe", 30: "msedge.exe"}
    count = reset_browser_connections(process_names=names, table=lambda: rows, close=lambda row: closed.append(row) or True)
    assert count == 2
    assert [row[5] for row in closed] == [10, 30]


def test_failure_closes_nothing_and_does_not_raise():
    def broken():
        raise OSError("no iphlpapi")

    assert reset_browser_connections(process_names={}, table=broken) == 0
