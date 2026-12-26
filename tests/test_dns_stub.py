"""DNS провайдера ведёт закрытый сайт на заглушку: сайту пишется настоящий адрес (отчёты 26.12.2026, yt3.ggpht.com)."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from orchestra import dns_stub, fallback_watch
from orchestra.dns_stub import StubWatch

STUB, REAL = "78.29.1.40", "142.250.74.46"


class World:
    def __init__(self, tmp_path) -> None:
        self.path, self.now = str(tmp_path / "stubs.json"), 1_800_000_000.0
        self.certificates = {STUB: ["block.provider.ru"], REAL: ["*.ggpht.com"]}
        self.answers = {"yt3.ggpht.com": [REAL], "facebook.com": ["157.240.205.35"], "x.com": ["162.159.140.229"]}
        self.verdicts, self.told, self.written, self.looked = {REAL: "alive"}, [], [], 0
        self.watch = self.start()

    def start(self) -> StubWatch:
        return StubWatch(tell=self.told.append, path=self.path, certificate=self._certificate, resolve=lambda name: self.answers.get(name, []),
                         probe=lambda ip, _name: self.verdicts.get(ip, "unknown"), apply=lambda *row: self.written.append(row) or True,
                         spawn=lambda work: work(), clock=lambda: self.now)

    def _certificate(self, ip, _name):
        self.looked += 1
        return self.certificates.get(ip, [])

    def fail(self, name, *, ip=STUB, why="client_alert", watch=None):
        return (watch or self.watch).suspect({"ev": "fail", "host": name.split(".", 1)[-1], "sni": name, "ip": ip, "why": why})


@pytest.fixture
def world(tmp_path) -> World:
    return World(tmp_path)


def test_the_real_address_is_written_when_the_browser_refused_a_foreign_certificate(world) -> None:
    assert world.fail("yt3.ggpht.com")
    assert world.written == [("yt3.ggpht.com", STUB, REAL)]
    assert (world.told[0].name, world.told[0].bad_ip, world.told[0].ip) == ("yt3.ggpht.com", STUB, REAL)
    assert dns_stub.known_stubs(world.path, now=world.now) == {STUB}
    assert not world.fail("yt3.ggpht.com") and len(world.told) == 1  # не чаще раза в полчаса


def test_a_name_with_a_dot_in_front_is_the_same_site(world) -> None:
    """«.www.google.com» в отчёте 22.0.1.122: проверка падала на пустой части имени."""
    assert world.watch.suspect({"ev": "fail", "host": "ggpht.com", "sni": ".yt3.ggpht.com", "ip": STUB, "why": "client_alert"})
    assert world.written == [("yt3.ggpht.com", STUB, REAL)]


def test_an_ordinary_failure_is_not_looked_at(world) -> None:
    assert not world.fail("yt3.ggpht.com", why="rst")
    assert not world.fail("78.29.1.0/24") and world.looked == 0


def test_a_server_of_the_site_itself_is_no_stub(world) -> None:
    world.certificates[STUB] = ["*.google.com", "*.ggpht.com"]  # кэш Google у провайдера: до него дошла обманка
    world.fail("yt3.ggpht.com")
    world.certificates[STUB] = ["default.cdn.net"]
    world.answers["www.site.org"] = ["78.29.200.5"]  # та же сеть: другой сервер того же CDN
    world.fail("www.site.org")
    world.fail("unknown.org")  # эталонные DNS молчат
    assert world.told == [] and world.written == []


def test_one_refusal_needs_a_real_address_that_answers(world) -> None:
    world.fail("facebook.com")  # имя режет фильтр: настоящий адрес принял соединение и молчит
    assert world.told == []
    world.now += 3600
    world.fail("yt3.ggpht.com")
    world.fail("facebook.com")  # теперь адрес известен как заглушка
    assert world.written[-1] == ("facebook.com", STUB, "157.240.205.35")


def test_two_sites_on_one_foreign_address_prove_a_stub(world) -> None:
    world.fail("facebook.com")
    world.fail("x.com")
    assert world.written == [("x.com", STUB, "162.159.140.229")]


def test_a_known_stub_is_fixed_at_once_after_a_restart_and_forgotten_in_a_week(world) -> None:
    world.fail("yt3.ggpht.com")
    world.now += 3600
    assert world.fail("facebook.com", why="rst", watch=world.start()) and world.written[-1][0] == "facebook.com"
    world.now += dns_stub.KEEP_S + 1
    assert not world.fail("x.com", why="rst", watch=world.start())


def test_the_row_stays_while_the_stub_is_known() -> None:
    now = datetime(2026, 12, 26, 15, 0)
    text = f"# >>> zapretgui:address-fallback begin >>>\n{REAL} yt3.ggpht.com # until {(now + timedelta(hours=3)).isoformat()}\n# <<< zapretgui:address-fallback end <<<\n"
    probe = type("P", (), {"verdict": "sni_block"})  # заглушка отвечает на соединение, как и настоящий адрес

    def _check(stubs):
        rows = []
        report = fallback_watch.check(now=now, read=lambda: text, resolve=lambda _n: [REAL], probe=lambda _ip: probe, alive=lambda *_a: True,
                                      search=lambda *_a: "", apply=lambda keep, drop, now: rows.append((keep, drop)), is_home=lambda _ip: True,
                                      originals={"yt3.ggpht.com": [STUB]}, stubs=stubs)
        return report, rows

    report, rows = _check({STUB})
    assert report.renewed == ["yt3.ggpht.com"] and rows == [({"yt3.ggpht.com": REAL}, set())]
    assert _check(frozenset())[0].dropped == ["yt3.ggpht.com"]


def test_the_journal_says_what_to_do() -> None:
    from orchestra.native_events import format_event

    line = format_event({"t": 1_800_000_000, "ev": "dns_stub", "pool": "tls", "host": "yt3.ggpht.com", "ip": REAL, "bad_ip": STUB})
    assert STUB in line and REAL in line and "Настройка DNS" in line
