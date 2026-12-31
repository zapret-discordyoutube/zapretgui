"""Zapret DNS замолчал: программа временно ставит другой сервер и потом возвращает прежний (владелец 2026-12-26)."""

from __future__ import annotations

import socket
import threading
from contextlib import nullcontext
from dataclasses import replace
from types import SimpleNamespace

import pytest

from config import zapret_dns
from dns import spare
from dns.adapters import DnsAdapter
from dns.dns_providers import DNS_PROVIDERS
from dns.state import DnsState

ETH, WIFI = "{eth}", "{wifi}"


def _addresses(name: str) -> tuple[str, ...]:
    return next(tuple(group[name]["ipv4"]) for group in DNS_PROVIDERS.values() if name in group)


class World:
    """Компьютер человека: адаптеры, сеть и часы; настройки — в памяти."""

    def __init__(self, monkeypatch, *, doh_supported: bool = True) -> None:
        self.now = 1_800_000_000.0
        self.zapret_alive, self.alive, self.resolves, self.internet = False, {"Quad9", "Dns.SB"}, False, True
        self.asked = 0
        self.events: list = []
        self.applied: list = []
        self.refuse: set[str] = set()
        self.permits = True
        self.engine_server = ""
        self.stored = {"server": "", "adapters": [], "since": 0.0, "returned_at": 0.0}
        self.enabled = True
        self.state = DnsState(
            adapters=(
                DnsAdapter(ETH, "Ethernet", "Intel", "ethernet", True, True, static_ipv4=zapret_dns.IPV4),
                DnsAdapter(WIFI, "Wi-Fi", "Realtek", "wifi", True, False, auto_ipv4=("192.168.0.1",)),
            ),
            doh_supported=doh_supported,
        )
        monkeypatch.setattr("settings.store.get_dns_spare", lambda: dict(self.stored))
        monkeypatch.setattr("settings.store.set_dns_spare", lambda **value: setattr(self, "stored", value))
        monkeypatch.setattr("settings.store.get_dns_spare_enabled", lambda: self.enabled)
        # без движка серверы стоят адресами, и видно, какой из них; путь через движок — в test_windows_10_…
        monkeypatch.setattr("dns.local_proxy.available", lambda system=None: not doh_supported)
        self.features: list = []
        monkeypatch.setattr("reports.features._submit", lambda area, name, result="", **fields: self.features.append((name, result, fields.get("server"))))
        self.watch = self.new_watch()

    def new_watch(self) -> spare.SpareWatch:
        return spare.SpareWatch(
            load_state=lambda: self.state, apply=self.apply, lock=threading.RLock(), tell=self.events.append,
            answers=self._ask, server_answers=self._server, resolves=lambda: self.resolves, internet=lambda: self.internet,
            permit=lambda: nullcontext() if self.permits else None, clock=lambda: self.now, sleep=lambda _s: None,
        )

    def _ask(self) -> bool:
        self.asked += 1
        return self.zapret_alive

    def _server(self, data, *, encrypted) -> bool:
        assert encrypted
        return any(data["ipv4"] == list(_addresses(name)) for name in self.alive)

    def put(self, guid: str, addresses: tuple[str, ...]) -> None:
        self.state = replace(self.state, adapters=tuple(
            replace(item, static_ipv4=addresses, auto_ipv4=() if addresses else ("192.168.0.1",)) if item.guid == guid else item
            for item in self.state.adapters))

    def apply(self, *, action, adapters, name="", data=None, ipv6_available=False, proxy_mode="") -> dict:
        self.applied.append((name or action, tuple(adapters), proxy_mode))
        if name in self.refuse:
            return {"plan": SimpleNamespace(valid=True, success_count=0), "state": None}
        for guid in adapters:
            self.put(guid, () if action == "auto" else ("127.0.0.1",) if proxy_mode else tuple(data["ipv4"]))
        if proxy_mode:
            self.state = replace(self.state, local_proxy_mode="doh", local_proxy_server=name)
        return {"plan": SimpleNamespace(valid=True, success_count=len(adapters)), "state": None}

    def on(self, guid: str = ETH) -> tuple[str, ...]:
        return next(item.static_ipv4 for item in self.state.adapters if item.guid == guid)


@pytest.fixture
def world(monkeypatch) -> World:
    return World(monkeypatch)


def test_a_silent_server_is_replaced_and_the_person_is_told(world) -> None:
    assert world.watch.step() == spare.DOWN_S
    assert world.on() == _addresses("Quad9") and world.on(WIFI) == ()
    assert world.stored["server"] == "Quad9" and world.stored["adapters"] == [ETH]
    assert [(event.kind, event.server) for event in world.events] == [("on", "Quad9")]
    assert ("spare", "on", "Quad9") in world.features


def test_nothing_changes_while_it_answers_or_windows_resolves_or_there_is_no_internet(world) -> None:
    world.zapret_alive = True
    assert world.watch.step() == spare.WATCH_S
    world.zapret_alive, world.resolves = False, True  # программе сеть закрыл брандмауэр, а у человека всё открывается
    assert world.watch.step() == spare.WATCH_S
    assert world.watch.step() == spare.WATCH_S
    assert [item for item in world.features if item[0] == "spare"] == [("spare", "not_needed", "")]  # сказано один раз
    world.resolves, world.internet = False, False
    assert world.watch.step() == spare.BUSY_S
    assert world.applied == [] and world.events == []


def test_one_lost_question_is_no_silence(world, monkeypatch) -> None:
    answers = iter([False, False, True])
    watch = world.new_watch()
    monkeypatch.setattr(watch, "_answers", lambda: next(answers))
    assert watch.step() == spare.WATCH_S and world.applied == []


def test_other_servers_are_not_asked_about_and_the_switch_is_respected(world) -> None:
    world.put(ETH, _addresses("Quad9"))
    assert world.watch.step() == spare.IDLE_S
    world.put(ETH, (zapret_dns.IPV4[0], "9.9.9.9"))  # рядом стоит второй сервер человека: Windows спросит его сама
    assert world.watch.step() == spare.IDLE_S
    world.put(ETH, zapret_dns.IPV4)
    world.enabled = False
    assert world.watch.step() == spare.IDLE_S
    assert world.asked == 0 and world.applied == []


def test_the_gate_is_asked_before_the_network(world) -> None:
    world.permits = False
    assert world.watch.step() == spare.BUSY_S and world.asked == 0


def test_the_first_server_that_answers_is_taken_and_the_last_resort_is_automatic(world) -> None:
    world.alive = {"Dns.SB"}
    world.watch.step()
    assert world.on() == _addresses("Dns.SB")
    world.put(ETH, zapret_dns.IPV4)
    world.stored = {"server": "", "adapters": [], "since": 0.0, "returned_at": 0.0}
    world.alive = set()
    world.watch.step()
    assert world.on() == () and world.stored["server"] == spare.AUTO


def test_a_server_that_was_not_written_is_not_remembered(world) -> None:
    world.refuse = {"Quad9"}
    world.watch.step()
    assert [name for name, *_ in world.applied] == ["Quad9", "Dns.SB"] and world.stored["server"] == "Dns.SB"


def test_it_comes_back_after_two_calm_minutes_also_after_a_restart(world) -> None:
    world.watch.step()
    world.now += 4000
    world.zapret_alive = True
    watch = world.new_watch()  # программу перезапустили: помнит только запись в настройках
    assert watch.step() == spare.CONFIRM_S and world.on() == _addresses("Quad9")
    world.now += spare.CALM_S
    assert watch.step() == spare.WATCH_S
    assert world.on() == tuple(_ for _ in zapret_dns.IPV4) and world.stored["adapters"] == [] and world.stored["returned_at"] == world.now
    assert world.events[-1].kind == "back" and world.events[-1].seconds == pytest.approx(4000 + spare.CALM_S)


def test_an_adapter_that_is_not_there_yet_still_gets_zapret_dns_back(world) -> None:
    """Отчёты 26.12.2026: компьютер включили вечером, сеть поднялась позже программы, и Quad9 остался навсегда."""
    world.watch.step()
    world.zapret_alive = True
    full, asked = world.state, world.asked
    watch = world.new_watch()
    for adapters in ((full.adapters[1],),  # адаптера ещё нет
                     (replace(full.adapters[0], static_ipv4=()), full.adapters[1]),  # есть, но без сети и без DNS
                     (replace(full.adapters[0], static_ipv4=(), auto_ipv4=_addresses("Quad9")), full.adapters[1])):  # настройка не прочиталась
        world.state = replace(full, adapters=adapters)
        assert watch.step() == spare.IDLE_S and world.stored["adapters"] == [ETH] and world.asked == asked
    world.state = full
    assert watch.step() == spare.CONFIRM_S
    world.now += spare.CALM_S
    assert watch.step() == spare.WATCH_S and world.on() == zapret_dns.IPV4 and world.stored["adapters"] == []


def test_an_adapter_that_is_gone_does_not_stop_the_watch_over_the_others(world) -> None:
    world.watch.step()
    world.state = replace(world.state, adapters=(world.state.adapters[1],))
    world.put(WIFI, zapret_dns.IPV4)
    assert world.watch.step() == spare.DOWN_S and world.on(WIFI) == _addresses("Quad9")
    assert set(world.stored["adapters"]) == {ETH, WIFI}
    world.now += spare.GONE_S + 1
    world.stored["since"] = world.now - spare.GONE_S - 1
    world.watch.step()
    assert world.stored["adapters"] == [WIFI]


def test_one_lost_answer_does_not_start_the_calm_minutes_again(world, monkeypatch) -> None:
    world.watch.step()
    world.zapret_alive = True
    watch = world.new_watch()
    assert watch.step() == spare.CONFIRM_S
    answers = iter([False, True])
    watch._answers = lambda: next(answers)
    world.now += spare.CALM_S
    assert watch.step() == spare.WATCH_S and world.on() == zapret_dns.IPV4


def test_a_server_that_falls_again_is_brought_back_only_after_half_an_hour(world) -> None:
    world.stored["returned_at"] = world.now - 600
    world.watch.step()
    world.zapret_alive = True
    world.watch.step()
    world.now += spare.CALM_S + 60
    assert world.watch.step() == spare.CONFIRM_S
    world.now += spare.CALM_AFTER_RELAPSE_S
    assert world.watch.step() == spare.WATCH_S


def test_the_choice_of_the_person_is_never_overwritten(world) -> None:
    world.watch.step()
    world.put(ETH, ("77.88.8.8", "77.88.8.1"))
    world.zapret_alive = True
    asked = world.asked
    assert world.watch.step() == spare.IDLE_S
    assert world.stored["adapters"] == [] and world.asked == asked and world.on()[0] == "77.88.8.8"


def test_a_choice_made_while_the_program_was_searching_wins(world) -> None:
    def _server(data, *, encrypted):
        world.put(ETH, ("77.88.8.8", "77.88.8.1"))
        return True

    watch = world.new_watch()
    watch._server_answers = _server
    assert watch.step() == spare.IDLE_S and world.applied == [] and world.stored["adapters"] == []


def test_a_spare_that_falls_silent_is_replaced_too(world) -> None:
    world.watch.step()
    since = world.stored["since"]
    world.now += 900
    world.alive = {"Dns.SB"}
    assert world.watch.step() == spare.DOWN_S
    assert world.on() == _addresses("Dns.SB") and world.stored["server"] == "Dns.SB" and world.stored["since"] == since


def test_windows_10_goes_through_the_built_in_encryption(monkeypatch) -> None:
    world = World(monkeypatch, doh_supported=False)
    world.put(ETH, ("127.0.0.1",))
    world.state = replace(world.state, local_proxy_mode="doh", local_proxy_server="Zapret DNS")
    world.watch.step()
    assert world.applied == [("Quad9", (ETH,), "doh")] and world.stored["adapters"] == [ETH]
    world.zapret_alive = True
    world.watch.step()
    world.now += spare.CALM_S
    world.watch.step()
    assert world.applied[-1] == ("Zapret DNS", (ETH,), "doh") and world.state.local_proxy_server == "Zapret DNS"


def test_forget_leaves_the_other_adapters(world) -> None:
    world.stored = {"server": "Quad9", "adapters": [ETH, WIFI], "since": 5.0, "returned_at": 0.0}
    assert spare.forget([WIFI]) and world.stored["adapters"] == [ETH] and world.stored["server"] == "Quad9"
    assert not spare.forget([WIFI])
    assert spare.forget([ETH]) and world.stored["server"] == "" and world.stored["since"] == 0.0


def test_the_spare_servers_are_in_the_list_and_encrypt() -> None:
    known = {name: data for group in DNS_PROVIDERS.values() for name, data in group.items()}
    assert all(known[name]["doh"] and not known[name].get("encrypted_only") for name in spare.SPARE_SERVERS)


def test_windows_resolves_when_one_of_the_two_names_opens(monkeypatch) -> None:
    def _lookup(name, *_args, **_kwargs):
        if name.endswith(".github.io"):
            raise socket.gaierror(11002, "timeout")
        return [("ok",)]

    monkeypatch.setattr(spare.socket, "getaddrinfo", _lookup)
    assert spare.system_resolves()
    monkeypatch.setattr(spare.socket, "getaddrinfo", lambda *_a, **_k: (_ for _ in ()).throw(socket.gaierror(11001, "no host")))
    assert not spare.system_resolves()


def test_settings_keep_the_record() -> None:
    from settings.normalize import normalize_dns

    record = {"server": "Quad9", "adapters": [ETH], "since": 7.0, "returned_at": 3.0}
    assert normalize_dns({"spare": record})["spare"] == record and normalize_dns({})["spare_enabled"] is True
    assert normalize_dns({"spare": {"adapters": "x", "since": "y"}})["spare"] == {"server": "", "adapters": [], "since": 0.0, "returned_at": 0.0}


def test_the_frequent_check_does_not_write_to_the_disk() -> None:
    from utils.probe_gate import DNS_SPARE, try_background

    for _ in range(2):  # и темп держит само наблюдение, шлюз не отказывает
        permit = try_background(DNS_SPARE, last_run=lambda _key: pytest.fail("чтение"), store_last_run=lambda *_: pytest.fail("запись"))
        assert permit is not None
        permit.release()


def test_the_choice_through_the_program_ends_the_spare(world, monkeypatch) -> None:
    from app.feature_facades import dns as facade

    world.stored = {"server": "Quad9", "adapters": [ETH], "since": 5.0, "returned_at": 0.0}
    monkeypatch.setattr("dns.apply_choice.DnsApply.execute", lambda self: {"plan": SimpleNamespace(success_count=1), "state": "old"})
    monkeypatch.setattr("dns.public.load_page_state", lambda: "fresh")
    result = facade.build_dns_feature().apply_choice(action="auto", adapters=[ETH])
    assert world.stored["adapters"] == [] and result["state"] == "fresh"


def test_the_notices_name_the_server_and_replace_each_other() -> None:
    from main.post_startup_dns_spare import notification_for

    on, back = notification_for(spare.SpareEvent("on", "Quad9")), notification_for(spare.SpareEvent("back", "auto", 60))
    assert "Quad9" in on["content"] and "Quad9" in on["tray_content"] and on["slot"] == back["slot"] and back["level"] == "success"
