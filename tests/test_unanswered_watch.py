"""Бан по IP: соединение без ответа на SYN видно в таблице TCP Windows (владелец 2026-12-18: pornhub 66.254.114.41)."""

from __future__ import annotations

from orchestra.native_events import format_event
from orchestra.unanswered_watch import MIN_WAIT, SYN_SENT, UnansweredWatch

ESTAB = 5


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def _watch(rows, names=None, own_pid=1):
    clock, sent = _Clock(), []
    watch = UnansweredWatch(table=lambda: list(rows), names_for=lambda ip: list((names or {}).get(ip, [])),
                            emit=sent.append, own_pid=own_pid, clock=clock, wall=lambda: 0.0)
    return watch, clock, sent


def test_a_connection_waiting_for_the_server_longer_than_min_wait_is_reported_with_its_name():
    rows = [(SYN_SENT, "66.254.114.41", 443, 50001, 77), (SYN_SENT, "66.254.114.41", 443, 50002, 77)]
    watch, clock, sent = _watch(rows, {"66.254.114.41": ["www.pornhub.com"]})
    assert watch.scan() == []
    clock.now += MIN_WAIT
    [event] = watch.scan()
    assert (event["ev"], event["host"], event["ip"], event["n"]) == ("unreach", "www.pornhub.com", "66.254.114.41", 2)
    line = format_event(event)
    assert "UNREACHABLE: www.pornhub.com" in line and "ищет сайту другой адрес" in line
    clock.now += 10
    assert watch.scan() == []  # один адрес — один раз за десять минут


def test_answered_local_own_and_other_ports_are_ignored():
    rows = [
        (ESTAB, "66.254.114.41", 443, 50001, 77),
        (SYN_SENT, "192.168.1.1", 443, 50002, 77),
        (SYN_SENT, "8.8.8.8", 853, 50003, 77),
        (SYN_SENT, "1.2.3.4", 443, 50004, 1),  # проверка адресов самой программы
    ]
    watch, clock, sent = _watch(rows)
    watch.scan()
    clock.now += 60
    assert watch.scan() == [] and sent == []


def test_a_connection_that_got_its_answer_starts_over():
    rows = [(SYN_SENT, "66.254.114.41", 443, 50001, 77)]
    watch, clock, sent = _watch(rows)
    watch.scan()
    rows.clear()
    clock.now += MIN_WAIT
    watch.scan()
    rows.append((SYN_SENT, "66.254.114.41", 443, 50001, 77))
    assert watch.scan() == []


def test_many_silent_addresses_at_once_mean_no_connection_not_a_ban():
    rows = [(SYN_SENT, f"5.5.5.{i}", 443, 50000 + i, 77) for i in range(1, 10)]
    watch, clock, sent = _watch(rows)
    watch.scan()
    clock.now += MIN_WAIT
    assert watch.scan() == []
