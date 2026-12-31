"""The built-in encrypted DNS is dead and the adapters ask only it: the person must not stay without the internet (dns.engine_watch)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from dns.engine_watch import SILENT_TIMES_RUNNING, EngineWatch
from dns.state import DnsCommandResult


class World:
    def __init__(self) -> None:
        self.answers = self.repairs = False
        self.running = False
        self.internet = True
        self.used = True
        self.reset: list[str] = []
        self.told: list[str] = []
        self.events: list[tuple] = []

    def repair(self) -> str:
        if self.repairs:
            self.running = self.answers = True
            return "поднят заново"
        return "служба не запустилась"

    def put_auto(self, guids):
        self.reset += guids
        self.used = False
        return DnsCommandResult(success=True)

    def watch(self) -> EngineWatch:
        from threading import RLock

        return EngineWatch(
            adapters=lambda: (SimpleNamespace(guid="{E}", name="Ethernet"),) if self.used else (), repair=self.repair, reset=self.put_auto,
            lock=RLock(), tell=self.told.append, answers=lambda: self.answers, running=lambda: self.running, internet=lambda: self.internet)


@pytest.fixture
def world(monkeypatch):
    from reports import features

    world = World()
    monkeypatch.setattr(features, "dns_engine_lost", lambda why, *, reset: world.events.append((why, reset)))
    return world


def test_a_dead_engine_that_does_not_rise_gives_the_automatic_dns_back(world):
    watch = world.watch()
    assert watch.step() is False and not world.reset, "одно молчание — ещё не беда"
    assert watch.step() is True
    assert world.reset == ["{E}"] and world.told == ["служба не запустилась"] and world.events == [("stopped", True)]


def test_a_dead_engine_is_raised_first(world):
    world.repairs = True
    watch = world.watch()
    watch.step()
    assert watch.step() is True and not world.reset and not world.told


def test_without_the_internet_nothing_is_changed(world):
    world.internet = False
    watch = world.watch()
    for _ in range(10):
        assert watch.step() is False
    assert not world.reset


def test_an_engine_whose_servers_are_closed_on_this_line_gets_more_time(world):
    world.running = True
    watch = world.watch()
    for _ in range(SILENT_TIMES_RUNNING - 1):
        assert watch.step() is False and not world.reset
    assert watch.step() is True and world.reset == ["{E}"] and world.events == [("silent", True)]


def test_nobody_uses_it_or_it_answers(world):
    world.used = False
    assert world.watch().step() is True
    world.used, world.answers = True, True
    watch = world.watch()
    assert all(watch.step() for _ in range(5)) and not world.reset


def test_the_notice_says_what_happened():
    from main.post_startup_dns_spare import engine_notification

    notice = engine_notification("служба не запустилась")
    assert "служба не запустилась" in notice["content"] and "автоматический DNS" in notice["content"]


def test_the_holder_of_port_53_is_named(tmp_path):
    from dns import local_proxy

    assert "занят: dnsmasq.exe." in local_proxy._busy_port_text(SimpleNamespace(port_53_holder=lambda: "dnsmasq.exe"))
    assert "Общий доступ" in local_proxy._busy_port_text(SimpleNamespace(port_53_holder=lambda: ""))
    assert "Общий доступ" in local_proxy._busy_port_text(object()), "не узнали — говорим, как раньше"


def test_a_silent_encrypted_server_tells_at_which_step(monkeypatch):
    import socket

    from utils import dns_wire

    with socket.create_server(("127.0.0.1", 0)) as server:
        result = dns_wire.query_doh("127.0.0.1", "example.com", dns_wire.TYPE_A, port=server.getsockname()[1], timeout_s=0.3)
    assert dns_wire.failure_text(result) == "сервер молчит: соединение есть, на приветствие с именем ответа нет"

    class Closed(socket.socket):
        def connect(self, _address):
            raise TimeoutError("timed out")

    with patch.object(dns_wire, "_open", lambda *_args: Closed()):
        result = dns_wire.query_doh("127.0.0.1", "example.com", dns_wire.TYPE_A, timeout_s=0.3)
    assert dns_wire.failure_text(result) == "сервер молчит: соединение не открылось"


def test_the_own_resolver_of_a_person_is_left_alone(monkeypatch):
    """127.0.0.1 is also the place of AdGuard Home and alike: only the engine this program has installed is watched."""
    from dns import local_proxy, runtime
    from dns.adapters import DnsAdapter
    from dns.state import DnsState

    adapter = DnsAdapter("{E}", "Ethernet", "", "ethernet", True, True, static_ipv4=("127.0.0.1",))
    monkeypatch.setattr(runtime, "load_state", lambda: DnsState(adapters=(adapter,)))
    monkeypatch.setattr(local_proxy, "is_ours", lambda: False)
    assert runtime.adapters_on_engine() == ()
    monkeypatch.setattr(local_proxy, "is_ours", lambda: True)
    assert runtime.adapters_on_engine() == (adapter,)


def test_the_engine_is_known_by_its_settings_file(tmp_path):
    from dns import local_proxy
    from dns.local_proxy_config import build_config

    system = SimpleNamespace(work_dir=lambda: tmp_path)
    assert local_proxy.is_ours(system) is False
    (tmp_path / local_proxy.CONFIG_NAME).write_text(build_config("dnscrypt", log_path="x", listen_ipv6=False), encoding="utf-8")
    assert local_proxy.is_ours(system) is True
