"""Переключение профиля hosts не ждёт одно и то же молчание сотни раз.

Отчёты 22–26.12.2026: смена профиля на AstraCat и Malw.link занимала в среднем 46 с, на DNS-AI 27 с. Молчащий DNS-сервер
профиля спрашивали отдельно о каждом имени, а молчащий посредник — отдельно для каждого сервиса.
"""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from hosts import address_engine as engine
from hosts import profile_dns, relay_check
from hosts import address_probe
from hosts.address_probe import ALIVE, DEAD, NO_ANSWER, NO_HELLO, UNKNOWN, Probe

PLANS = [SimpleNamespace(profile_id="astracat", passport=None, hosts=[f"name{number}.example" for number in range(300)])]
UNITS = {("service%d" % number, "p", "", "9.9.9.9"): ("9.9.9.9", f"site{number}.example", "") for number in range(90)}


class Count:
    def __init__(self, answer) -> None:
        self.calls, self._answer, self._lock = 0, answer, threading.Lock()

    def __call__(self, *args):
        with self._lock:
            self.calls += 1
        return self._answer(*args)


def test_a_silent_profile_server_is_not_asked_about_every_name():
    ask = Count(lambda *_a: None)
    assert engine._ask_profile_servers(PLANS, ask, set(), False) == ({}, set())
    assert ask.calls <= engine.SERVER_SILENT_AFTER + engine.MAX_WORKERS  # только те, кто уже спрашивал


def test_a_server_that_missed_some_names_is_asked_about_all():
    ask = Count(lambda _profile, host, _v6: None if host.endswith(("0.example", "1.example", "2.example")) else ["5.5.5.5"])
    fresh, _released = engine._ask_profile_servers(PLANS, ask, {"5.5.5.5"}, False)
    assert ask.calls == 300 and len(fresh) == 210


def test_a_slow_profile_server_does_not_hold_the_person_longer_than_the_limit(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(engine, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    def slow(*_a):
        clock[0] += 0.5
        return ["5.5.5.5"]

    ask = Count(slow)
    fresh, released = engine._ask_profile_servers(PLANS, ask, {"5.5.5.5"}, False)
    assert ask.calls <= engine.ASK_BUDGET_S / 0.5 + 1 + engine.MAX_WORKERS
    assert len(fresh) == ask.calls and released == set()  # кого не спросили, про тех ничего не решено


def test_names_are_not_released_when_the_server_was_not_asked_about_all(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(engine, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    def answer(_profile, host, _v6):
        clock[0] += 0.5
        return ["8.8.4.4"] if host == "name0.example" else ["5.5.5.5"]  # новый посредник виден пока у одного имени

    ask = Count(answer)
    assert engine._ask_profile_servers(PLANS, ask, {"5.5.5.5"}, False)[1] == set()
    monkeypatch.setattr(engine, "ASK_BUDGET_S", 1e9)
    assert engine._ask_profile_servers(PLANS, ask, {"5.5.5.5"}, False)[1] == {("astracat", "name0.example")}


def test_a_relay_that_keeps_silent_after_the_connection_stays_unclear_without_waiting_for_each_service():
    probe = Count(lambda *_a: Probe(UNKNOWN, reason=NO_HELLO))
    found = engine._probe_all(UNITS, probe)
    assert probe.calls <= engine.MUTE_AFTER + engine.MAX_PER_ADDRESS
    assert {item.verdict for item in found.values()} == {UNKNOWN}  # неясный адрес не убирается


def test_probes_that_did_not_fit_the_limit_leave_the_address_unclear(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(engine, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    def slow(*_a):
        clock[0] += 1.0
        return Probe(ALIVE, 1000.0)

    probe = Count(slow)
    verdicts = [item.verdict for item in engine._probe_all(UNITS, probe).values()]
    assert probe.calls <= engine.PROBE_BUDGET_S + 1 + engine.MAX_PER_ADDRESS
    assert verdicts.count(ALIVE) == probe.calls and verdicts.count(UNKNOWN) == 90 - probe.calls


def test_the_line_to_an_address_is_measured_once(monkeypatch):
    monkeypatch.setattr(address_probe, "_measured", {})
    measure = Count(lambda _ip, _ms: (20.0, 0, 6))
    monkeypatch.setattr(address_probe, "_quality", measure)
    assert [address_probe._alive("1.1.1.1", 50.0, 20.0).connect_ms for _ in range(5)] == [20.0] * 5
    address_probe._alive("2.2.2.2", 50.0, 20.0)
    assert measure.calls == 2


def test_a_dead_relay_is_not_probed_for_every_service():
    probe = Count(lambda *_a: Probe(DEAD, reason=NO_ANSWER))
    found = engine._probe_all(UNITS, probe)
    assert probe.calls <= engine.SILENT_AFTER + engine.MAX_PER_ADDRESS
    assert len(found) == 90 and {item.verdict for item in found.values()} == {DEAD}


@pytest.mark.parametrize("other", [Probe(ALIVE, 20.0), Probe(DEAD, reason="чужой сертификат")])
def test_a_relay_that_takes_connections_is_probed_for_each_service(other):
    """Соединился хоть раз — дальше ответ зависит от имени сайта, и каждый сервис проверяется сам."""
    first = threading.Event()

    def answer(_address, host, _front):
        if host == "site0.example":
            first.set()
            return other
        first.wait(5)
        return Probe(DEAD, reason=NO_ANSWER) if host in ("site1.example", "site2.example", "site3.example") else other

    probe = Count(answer)
    engine._probe_all(UNITS, probe)
    assert probe.calls == 90


def test_one_write_asks_a_relay_once(monkeypatch):
    asked = []
    monkeypatch.setattr(relay_check, "_connects", lambda address: asked.append(address) or address == "2.2.2.2")
    rows, answers = [("a.example", "1.1.1.1"), ("b.example", "2.2.2.2")], {}
    for _ in range(3):
        assert relay_check.unreachable_relays(rows, {"1.1.1.1", "2.2.2.2"}, answers=answers) == ["1.1.1.1"]
    assert sorted(asked) == ["1.1.1.1", "2.2.2.2"]
    relay_check.unreachable_relays(rows, {"1.1.1.1", "2.2.2.2"})  # другая запись спрашивает заново
    assert len(asked) == 4


def test_the_address_of_the_server_that_answered_is_asked_first(monkeypatch):
    monkeypatch.setattr(profile_dns, "_answered_by", {})
    monkeypatch.setattr(profile_dns, "_server", lambda _profile: (["2.2.2.2"], "dns.example", 443, "/dns-query"))
    asked = []

    def query(address, _host, rtype, **_options):
        asked.append(address)
        return SimpleNamespace(answered=address == "2.2.2.2", values=lambda _rtype: ["7.7.7.7"])

    for host in ("a.example", "b.example"):
        assert profile_dns.ask_profile("astracat", host, query=query, host_addresses=lambda _name: ["1.1.1.1"]) == ["7.7.7.7"]
    assert asked == ["1.1.1.1", "2.2.2.2", "2.2.2.2"]


def test_a_server_with_many_addresses_is_found_by_one_wait(monkeypatch):
    """У GeoHide девять адресов: одно имя пробует три, но разные имена вместе обходят все."""
    monkeypatch.setattr(profile_dns, "_answered_by", {})
    own = [f"1.1.1.{number}" for number in range(9)]
    monkeypatch.setattr(profile_dns, "_server", lambda _profile: (own[:2], "dns.example", 443, "/dns-query"))
    first, tries = set(), []

    def query(address, _host, _rtype, **_options):
        tries.append(address)
        return SimpleNamespace(answered=False, values=lambda _rtype: [])

    for number in range(60):
        tries.clear()
        assert profile_dns.ask_profile("geohide", f"name{number}.example", query=query, host_addresses=lambda _name: own) is None
        assert len(tries) == profile_dns.MAX_TRIES
        first.add(tries[0])
    assert first == set(own)
