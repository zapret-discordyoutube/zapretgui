"""Провайдер чудит: молчат сайты, которым обход не нужен, и человек узнаёт об этом один раз (отчёты 26.12.2026, AS35815)."""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from orchestra import provider_watch
from orchestra.event_view import feed_line, matches
from orchestra.provider_watch import ProviderWatch, proven_from
from orchestra.status import Facts, Status, status_of

SITES = {"vk.ru": "87.240.129.1", "ya.ru": "77.88.55.1", "mail.ru": "94.100.180.1", "ozon.ru": "185.73.193.1"}


class Line:
    def __init__(self, proven=None) -> None:
        self.now, self.changes = 1_800_000_000.0, []
        self.watch = ProviderWatch({host: [9.0, 0.0] for host in SITES} if proven is None else proven, is_home=lambda ip: ip in SITES.values(), clock=lambda: self.now)

    def one(self, host, ip, ok, *, strategy="pass", why="silent", pool="tls"):
        change = self.watch.note({"ev": "success" if ok else "fail", "pool": pool, "host": host, "ip": ip, "strategy": strategy, "why": "" if ok else why})
        if change:
            self.changes.append(change)

    def minutes(self, count, ok, *, sites=SITES, **more):
        for _ in range(int(count * 6)):
            self.now += 10
            for host, ip in sites.items():
                self.one(host, ip, ok, **more)

    @property
    def kinds(self):
        return [change["ev"] for change in self.changes]


def test_the_provider_is_named_after_two_minutes_and_its_end_is_told_once() -> None:
    line = Line()
    line.minutes(5, True)
    line.minutes(1.5, False)
    assert not line.changes  # минутный сбой никому не интересен
    line.minutes(10, False)
    assert line.kinds == ["provider_down"] and line.watch.down_since
    assert line.changes[0]["n"] == 4 and set(line.changes[0]["sites"]) < set(SITES) and len(line.changes[0]["sites"]) == 3
    line.minutes(1, True)
    assert line.kinds == ["provider_down"]  # ожило на минуту — ещё не конец
    line.minutes(4, True)
    assert line.kinds == ["provider_down", "provider_up"] and not line.watch.down_since
    assert line.changes[1]["sec"] > 600


def test_a_new_block_is_not_the_provider_s_trouble() -> None:
    line = Line()
    for _ in range(60):  # закрытые сайты перестали открываться со своими стратегиями, обычные живы
        line.now += 10
        for number in range(6):
            line.one(f"blocked{number}.com", f"5.5.{number}.1", False, strategy="multisplit_1")
        for host, ip in SITES.items():
            line.one(host, ip, True)
    line.minutes(5, False, strategy="multisplit_1")  # и молчание обычных сайтов со стратегией — не свидетельство
    assert not line.changes


def test_two_dead_sites_a_foreign_reset_or_a_working_majority_say_nothing() -> None:
    line = Line()
    line.minutes(10, False, sites=dict(list(SITES.items())[:2]))
    assert not line.changes
    line = Line()
    line.minutes(10, False, why="rst")  # сервер ответил, хоть и отказом: линия жива
    assert not line.changes
    line = Line()
    for _ in range(60):  # три сайта молчат, а всё остальное с обходом открывается
        line.now += 10
        for host, ip in list(SITES.items())[:3]:
            line.one(host, ip, False)
        for number in range(8):
            line.one(f"site{number}.com", f"5.5.{number}.1", True, strategy="multisplit_1")
    assert not line.changes


def test_silent_foreign_servers_alone_are_not_the_provider() -> None:
    """Отчёт 03d17a: gcrenwp.top, 7471.top и pmman.tech замолчали сами, VK и Яндекс открывались."""
    strange = {"gcrenwp.top": "5.5.1.1", "7471.top": "5.5.2.1", "pmman.tech": "5.5.3.1"}
    line = Line(proven={host: [9.0, 0.0] for host in (*strange, *SITES)})
    line.minutes(10, False, sites=strange)
    assert not line.changes
    line.minutes(4, False, sites={**strange, "vk.ru": SITES["vk.ru"]})
    assert line.kinds == ["provider_down"] and line.changes[0]["sites"][0] == "vk.ru"  # знакомый сайт назван первым


def test_sites_never_seen_open_are_no_witnesses_and_the_base_remembers_them() -> None:
    line = Line(proven={})
    line.minutes(10, False)
    assert not line.changes
    rows = [(host, "pass_9d4e" if host == "vk.ru" else "pass", 5.4, 0.2) for host in SITES] + [("youtube.com", "multisplit_1", 90, 0), ("bad.ru", "pass", 3, 40)]
    known = proven_from(rows)
    assert set(known) == {*SITES, "bad.ru"}
    line = Line(proven=known)
    line.minutes(4, False)
    assert line.kinds == ["provider_down"]


def test_the_engine_s_own_word_about_the_line_counts() -> None:
    line = Line()
    for _ in range(16):  # движок придерживает неудачи и говорит только о линии
        line.now += 10
        change = line.watch.note({"ev": "line_down", "n": 4})
        if change:
            line.changes.append(change)
        line.one("vk.ru", SITES["vk.ru"], False)
    assert line.kinds == ["provider_down"] and line.changes[0]["sites"] == ["vk.ru"]
    bare = _notice({**line.changes[0], "sites": []})
    assert "Не открываются даже сайты, которым обход не нужен. " in bare["content"]


def test_silence_of_the_person_ends_it_without_a_word() -> None:
    line = Line()
    line.minutes(5, False)
    line.now += provider_watch.FORGET_S + 60
    line.one("other.com", "5.5.5.5", True)
    assert line.kinds == ["provider_down", "provider_up"] and line.changes[1]["forgotten"]
    assert _notice(line.changes[1])["dismiss"]


def _notice(event, vpn=False):
    from main.post_startup_provider import notification_for

    return notification_for(event, vpn=vpn)


def test_the_notice_names_the_sites_and_what_to_do() -> None:
    line = Line()
    line.minutes(5, False)
    line.minutes(5, True)
    down, up = (_notice(event) for event in line.changes)
    assert down["title"] == "Похоже, проблема у провайдера" and "ozon.ru" in down["content"] and "Zapret тут ни при чём" in down["content"]
    assert "роутер" in down["content"] and down["slot"] == up["slot"] and up["level"] == "success" and down["duration"] == -1
    vpn = _notice(line.changes[0], vpn=True)
    assert vpn["title"] == "Похоже, проблема у провайдера или VPN" and "Отключите VPN" in vpn["content"]


def test_a_flapping_line_is_told_once_an_hour(monkeypatch) -> None:
    from main import post_startup_provider

    monkeypatch.setattr(post_startup_provider, "is_startup_host_alive", lambda _host: True)
    now, shown = [0.0], []
    post_startup_provider.install_provider_notice(object(), notify=shown.append, clock=lambda: now[0])
    down = {"ev": "provider_down", "sec": 130, "n": 3, "sites": ["vk.ru"]}
    up = {"ev": "provider_up", "sec": 600, "n": 0}
    try:
        for minute in (0, 20, 40):
            now[0] = minute * 60.0
            provider_watch.tell(down)
            provider_watch.tell(up)
        assert [item["level"] for item in shown] == ["warning", "success"]
        now[0] = 3700.0
        provider_watch.tell(down, vpn=True)
        assert len(shown) == 3 and "VPN" in shown[2]["title"]
    finally:
        provider_watch.on_change(None)


def test_the_runner_writes_the_line_the_feed_and_the_card(tmp_path, monkeypatch) -> None:
    from orchestra.orchestra_runner import OrchestraRunner

    runner, lines, told, sent = OrchestraRunner.__new__(OrchestraRunner), [], [], []
    seen: list[dict] = []
    runner.store = SimpleNamespace(rows=lambda *_a: [(host, "pass", 9, 0) for host in SITES])
    runner.vpn_tunnels = {"wg": "wg"}
    runner._home_set = SimpleNamespace(contains=lambda ip: ip in SITES.values())
    runner._remember_event, runner._emit = seen.append, lines.append
    monkeypatch.setattr("reports.public.submit_feature", lambda *args, **more: sent.append(args))
    clock = [1_800_000_000.0]
    monkeypatch.setattr(provider_watch.time, "time", lambda: clock[0])
    provider_watch.on_change(lambda event, vpn: told.append((event["ev"], vpn)))
    try:
        for _ in range(20):
            clock[0] += 10
            for host, ip in SITES.items():
                runner._watch_provider({"ev": "fail", "pool": "tls", "host": host, "ip": ip, "strategy": "pass", "why": "retrans"})
    finally:
        provider_watch.on_change(None)
    assert told == [("provider_down", True)] and sent == [("orchestra", "provider_down", "")] and runner.provider_down_since()
    assert "📡 PROVIDER: похоже, проблема у провайдера" in lines[0] and "Стратегии тут ни при чём" in lines[0]
    row = feed_line(seen[0], {})
    assert row.word == "похоже, проблема у провайдера" and "не открываются сайты" in row.reason and matches(row, text="", only_important=True)


def test_the_card_of_the_page_says_it() -> None:
    now = time.time()
    view = status_of(Facts(running=True, events_total=50, locked_sites=9, provider_down_since=now - 300, now=now))
    assert view.status is Status.WAITING and view.title == "Похоже, проблема у провайдера" and "Уже 5 мин" in view.detail
    assert status_of(Facts(running=False, provider_down_since=now - 300, now=now)).status is Status.STOPPED


@pytest.mark.parametrize("ip, network", [("87.240.129.7", "87.240.129"), ("[2a00:1450:4010:c08::88]", "2a00:1450:4010"), ("", "")])
def test_networks(ip, network) -> None:
    assert provider_watch._network(ip) == network
