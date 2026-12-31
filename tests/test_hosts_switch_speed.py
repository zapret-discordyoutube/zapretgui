"""Переключение профиля hosts не ждёт одно и то же молчание сотни раз.

Отчёты 22–26.12.2026: смена профиля на AstraCat и Malw.link занимала в среднем 46 с, на DNS-AI 27 с. Молчащий DNS-сервер
профиля спрашивали отдельно о каждом имени, а молчащий посредник — отдельно для каждого сервиса.
"""

from __future__ import annotations

import threading
import time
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


def test_a_silent_relay_is_known_to_the_address_check(monkeypatch):
    """22.0.1.129 на win10: молчание посредника узнала запись, а проверка адресов ждала его ещё раз."""
    from hosts import commands

    monkeypatch.setattr(address_probe, "check_address", lambda *_a, **_k: pytest.fail("этот адрес уже промолчал"))
    probed = {}
    monkeypatch.setattr(
        engine, "check_selection", lambda *_a, probe, **_k: probed.update(dead=probe("1.1.1.1", "a.example", "")) or (None, engine.EngineReport())
    )
    commands.check_addresses({}, why=commands_why(), silent=["1.1.1.1"])
    assert probed["dead"] == Probe(DEAD, reason=NO_ANSWER)


def commands_why():
    from utils.probe_gate import Why

    return Why.USER


class Slow:
    """Попытки соединения: сколько каждая длится и чем кончается."""

    def __init__(self, *attempts) -> None:
        self._attempts, self._lock = list(attempts), threading.Lock()

    def __call__(self, _address) -> bool:
        with self._lock:
            seconds, connected = self._attempts.pop(0)
        time.sleep(seconds)
        return connected


@pytest.mark.parametrize(
    "attempts, connected, seconds",
    [
        ([(1.0, False), (1.0, False)], False, 1.4),  # подряд было бы 2,2
        ([(1.0, False), (0.0, True)], True, 0.5),  # первый запрос потерялся: второй не ждёт его конца
        ([(0.0, True)], True, 0.2),
    ],
)
def test_the_second_attempt_does_not_wait_for_the_end_of_the_first(monkeypatch, attempts, connected, seconds):
    monkeypatch.setattr(relay_check, "RETRY_PAUSE_S", 0.2)
    monkeypatch.setattr(relay_check, "_connect_once", Slow(*attempts))
    started = time.monotonic()
    assert relay_check._connects("1.1.1.1") is connected
    assert time.monotonic() - started < seconds


def test_one_answer_is_enough_to_know_the_internet_is_there(monkeypatch):
    silent, _answers = relay_check.CONTROL_ADDRESSES
    monkeypatch.setattr(relay_check, "_connects", lambda address: bool(time.sleep(1.5)) if address == silent else True)
    started = time.monotonic()
    assert relay_check.internet_reachable() is True
    assert time.monotonic() - started < 1.0


@pytest.fixture
def server(monkeypatch):
    """DNS-сервер профиля с адресами 1.1.1.0…8; отвечают только те, что в ``alive``."""
    monkeypatch.setattr(profile_dns, "_found", {})
    monkeypatch.setattr(profile_dns, "_server", lambda _profile: (["1.1.1.0", "1.1.1.1"], "dns.example", 443, "/dns-query"))
    state = SimpleNamespace(alive=set(), asked=[], own=[f"1.1.1.{number}" for number in range(9)], deaf_to="")

    def query(address, host, _rtype, **_options):
        state.asked.append((address, host))
        return SimpleNamespace(answered=address in state.alive and host != state.deaf_to, rcode=0, values=lambda _rtype: ["7.7.7.7"])

    state.ask = lambda host: profile_dns.ask_profile("geohide", host, query=query, host_addresses=lambda _name: state.own)
    return state


def test_a_silent_server_is_found_out_once_for_all_names(server):
    assert [server.ask(f"name{number}.example") for number in range(60)] == [None] * 60
    assert sorted(server.asked) == [(address, "name0.example") for address in server.own]


def test_the_address_that_answered_serves_all_names(server):
    server.alive = {"1.1.1.7"}
    assert [server.ask(host) for host in ("a.example", "b.example", "c.example")] == [["7.7.7.7"]] * 3
    assert server.asked[-3:] == [("1.1.1.7", "a.example"), ("1.1.1.7", "b.example"), ("1.1.1.7", "c.example")]


def test_a_name_without_an_answer_does_not_silence_the_server(server):
    server.alive, server.deaf_to = {"1.1.1.1"}, "b.example"
    assert [server.ask(host) for host in ("a.example", "b.example", "c.example")] == [["7.7.7.7"], None, ["7.7.7.7"]]
    assert server.asked.count(("1.1.1.1", "b.example")) == profile_dns.NAME_TRIES


def test_the_server_is_asked_anew_after_a_while(server, monkeypatch):
    assert server.ask("a.example") is None
    server.alive = {"1.1.1.0"}
    assert server.ask("a.example") is None
    monkeypatch.setattr(profile_dns, "SERVER_KEPT_S", -1.0)
    assert server.ask("a.example") == ["7.7.7.7"]


@pytest.mark.parametrize("left, lost", [([], True), ([("site.example", "9.9.9.9")], True), ([("led.example", "5.5.5.6")], False)])
def test_a_service_without_any_relay_is_not_called_switched_on(monkeypatch, left, lost):
    """«ChatGPT включён: astracat» при единственном молчащем посреднике: в hosts остались обычные адреса сайта."""
    from hosts import proxy_domains

    shipped = [("led.example", "5.5.5.5"), ("site.example", "9.9.9.9")]
    monkeypatch.setattr(proxy_domains, "load_shipped_catalog", lambda: "shipped")
    monkeypatch.setattr(proxy_domains, "_load_catalog", lambda: "checked")
    monkeypatch.setattr(proxy_domains, "relay_addresses_of", lambda _catalog: {"5.5.5.5"})
    monkeypatch.setattr(proxy_domains, "_get_profile_rows", lambda catalog, *_a: shipped if catalog == "shipped" else left)
    assert proxy_domains.without_any_relay({"ChatGPT": "astracat"}) == ({"ChatGPT"} if lost else set())
