"""Плитка hosts не отскакивает: щелчок → настоящий файл → снимок страницы.

Отчёты людей, декабрь 2026: «иногда hosts не переключается, просто отскакивает назад». Плитка угадывалась по
адресам в файле, и всё, что меняло адреса помимо человека, её гасило. Здесь — поставленный каталог, настоящая
запись во временный файл и настоящий снимок; подменены только сеть и настройки.
"""

from __future__ import annotations

import pytest

from hosts import commands, hosts as hosts_module, page_snapshot, proxy_domains, relay_check
from hosts.catalog_overlay import LEFT_OUT

BEGIN = "# >>> zapretgui:hosts managed begin >>>"


class _World:
    def __init__(self, path):
        self.path = path
        self.saved: dict[str, str] = {}
        self.engine: dict = {}
        self.silent: set[str] = set()
        self.online = True
        self.journal: list[tuple[str, str]] = []
        self.events: list[tuple] = []

    def shown(self) -> dict[str, str]:
        snapshot = page_snapshot.load_page_snapshot()
        return {entry.name: entry.current for entry in snapshot.services if entry.current}

    def entry(self, name):
        return page_snapshot.load_page_snapshot().service(name)

    def text(self) -> str:
        return self.path.read_text(encoding="utf-8-sig")

    def leave_out(self, service: str, profile: str, names=None) -> None:
        """Проверка адресов убрала имена: все их посредники молчат."""
        catalog = proxy_domains.load_shipped_catalog()
        rows = [(host.lower(), ip) for host, ip in proxy_domains._get_profile_rows(catalog, service, profile)]
        gone = {host for host, _ip in rows} if names is None else {name.lower() for name in names}
        pairs = [[host, ip] for host, ip in rows if host not in gone] + [[host, LEFT_OUT] for host in sorted(gone)]
        proxy_domains.set_engine_overlay(
            {
                "catalog": catalog.content_sha256,
                "services": {catalog.service_id_by_name[service]: {profile: pairs}},
            }
        )


@pytest.fixture
def world(tmp_path, monkeypatch):
    # другого работающего профиля нет: как он ищется и встаёт вместо молчащего — в test_hosts_profile_health
    monkeypatch.setattr(commands, "_find_working_profiles", lambda **_kwargs: set())
    from platforms.windows.hosts_file import WindowsHostsFile

    path = tmp_path / "hosts"
    path.write_text("127.0.0.1 localhost\n", encoding="utf-8")
    state = _World(path)
    store = proxy_domains.settings_store
    monkeypatch.setattr(hosts_module, "_platform_hosts", lambda: WindowsHostsFile())
    monkeypatch.setattr(hosts_module, "HOSTS_PATH", path)
    monkeypatch.setattr(hosts_module, "is_ipv6_available", lambda: True)
    monkeypatch.setattr("hosts.ipv6_detection.is_ipv6_available", lambda: True)
    monkeypatch.setattr(hosts_module, "internet_reachable", lambda: state.online)
    monkeypatch.setattr(relay_check, "_connects", lambda address: state.online and address not in state.silent)
    monkeypatch.setattr(store, "get_hosts_selection", lambda: dict(state.saved))
    monkeypatch.setattr(store, "set_hosts_selection", lambda value: (state.saved.clear(), state.saved.update(value), True)[-1])
    monkeypatch.setattr(store, "get_hosts_engine", lambda: dict(state.engine))
    monkeypatch.setattr(store, "set_hosts_engine", lambda value: (state.engine.clear(), state.engine.update(value), True)[-1])
    # Свежих посредников у DNS-сервера профиля нет: сеть в тестах не трогается.
    monkeypatch.setattr(commands, "check_addresses", lambda *_args, **_kwargs: None)
    monkeypatch.setattr("log.log.log", lambda message, level="INFO", **_kwargs: state.journal.append((level, str(message))))
    monkeypatch.setattr(
        "reports.features._submit", lambda area, name, result="", **fields: state.events.append((area, name, result, fields))
    )
    monkeypatch.setattr(page_snapshot, "_SNAPSHOT", None)
    hosts_module.invalidate_hosts_file_cache()
    proxy_domains.invalidate_hosts_catalog_cache()
    yield state
    hosts_module.invalidate_hosts_file_cache()
    proxy_domains.invalidate_hosts_catalog_cache()


def _relays(service: str, profile: str) -> list[str]:
    known = {address.casefold() for address in proxy_domains.get_relay_addresses()}
    rows = proxy_domains.get_service_domain_ip_rows(service, profile)
    return list(dict.fromkeys(ip for _host, ip in rows if ip.casefold() in known))


def _service_with_relays(at_least: int) -> tuple[str, str]:
    for service in proxy_domains.get_all_services():
        for profile in proxy_domains.get_service_available_dns_profiles(service):
            if len(_relays(service, profile)) >= at_least:
                return service, profile
    raise AssertionError("в каталоге нет сервиса с таким числом посредников")


def test_every_service_stays_on_when_one_of_its_relays_is_silent(world):
    checked = 0
    for service in proxy_domains.get_all_services():
        for profile in proxy_domains.get_service_available_dns_profiles(service):
            relays = _relays(service, profile)
            if len(relays) < 2:
                continue
            world.silent = {relays[0]}
            commands.apply_hosts_changes({}, clear=True)
            result = commands.apply_hosts_changes({service: profile})
            assert result.success, (service, profile, result.message)
            assert relays[0] not in world.text()
            assert result.snapshot.service(service).current == profile, (service, profile)
            checked += 1
    assert checked > 80


def test_address_check_that_changes_addresses_does_not_switch_the_tile_off(world):
    service, profile = _service_with_relays(1)
    commands.apply_hosts_changes({service: profile})
    world.leave_out(service, profile)

    # Набор адресов уже другой, а файл ещё прежний: это окно и гасило плитку.
    assert world.shown() == {service: profile}

    # Фоновая сверка: писать нечего, но сервис включён — остаётся пустой блок, а плитка говорит «нет ответа».
    assert commands.refresh_applied_selection().changed
    assert BEGIN in world.text()
    assert world.shown() == {service: profile}
    assert world.entry(service).idle

    # Посредники ответили: строки возвращаются сами.
    proxy_domains.set_engine_overlay({})
    assert commands.refresh_applied_selection().changed
    assert world.shown() == {service: profile}
    assert not world.entry(service).idle


def test_a_service_whose_relays_are_all_gone_is_refused_even_if_usual_addresses_are_left(world, monkeypatch):
    """22.0.1.129 на win10: «ChatGPT включён: astracat», а единственный посредник профиля не отвечал."""
    catalog = proxy_domains.load_shipped_catalog()
    known = proxy_domains.relay_addresses_of(catalog)
    for service in proxy_domains.get_all_services():
        for profile in proxy_domains.get_service_available_dns_profiles(service):
            rows = proxy_domains._get_profile_rows(catalog, service, profile)
            led = {host for host, ip in rows if ip.casefold() in known}
            if led and led != {host for host, _ip in rows}:
                break
        else:
            continue
        break
    else:
        raise AssertionError("в каталоге нет сервиса с посредником и обычными адресами вместе")
    world.silent = {ip for _host, ip in rows}
    monkeypatch.setattr(commands, "check_addresses", lambda *_a, **_k: world.leave_out(service, profile, led))
    before = world.text()
    result = commands.apply_hosts_changes({service: profile})
    assert not result.success and result.refused == (service,)
    assert "не отвечает ни один" in result.message
    assert world.text() == before and world.saved == {} and world.shown() == {}


def test_name_left_out_by_the_check_does_not_move_the_choice_to_another_profile(world):
    for service in proxy_domains.get_all_services():
        profiles = [item for item in proxy_domains.get_service_available_dns_profiles(service)]
        if len(profiles) < 2:
            continue
        profile = profiles[-1]
        hosts = list(dict.fromkeys(host for host, _ip in proxy_domains.get_service_domain_ip_rows(service, profile)))
        world.leave_out(service, profile, hosts[:1])
        world.saved.clear()
        world.saved[proxy_domains.load_shipped_catalog().service_id_by_name[service]] = profile
        assert proxy_domains.load_user_hosts_selection() == {service: profile}
        assert profile in proxy_domains.get_service_available_dns_profiles(service)
        rows = proxy_domains.get_service_domain_ip_rows(service, profile)
        assert hosts[0] not in {host for host, _ip in rows}
        proxy_domains.set_engine_overlay({})


def test_a_dead_service_does_not_block_another_switch_and_stays_chosen(world):
    service, profile = _service_with_relays(1)
    commands.apply_hosts_changes({service: profile})
    world.leave_out(service, profile)
    commands.refresh_applied_selection()
    world.silent = set(_relays(service, profile)) | {ip for _h, ip in proxy_domains._get_profile_rows(
        proxy_domains.load_shipped_catalog(), service, profile)}

    result = commands.apply_hosts_changes({"Discord": "hosts"})

    assert result.success and not result.refused
    assert world.shown() == {service: profile, "Discord": "hosts"}
    result = commands.apply_hosts_changes({"Discord": None})
    assert result.success
    assert world.shown() == {service: profile}


def test_service_without_a_single_relay_is_refused_alone_with_a_reason(world):
    service, profile = _service_with_relays(1)
    world.silent = set(_relays(service, profile))

    result = commands.apply_hosts_changes({service: profile, "Discord": "hosts"})

    assert result.success
    assert result.refused == (service,)
    assert result.touched == ("Discord",)
    assert world.shown() == {"Discord": "hosts"}
    assert "Не включено" in result.message
    assert any(event[1:3] == ("switch", "refused") for event in world.events)

    # Один отказанный сервис: ничего не записано, причина названа.
    before = world.text()
    result = commands.apply_hosts_changes({service: profile})
    assert not result.success and result.refused == (service,)
    assert "не отвечает ни один сервер-посредник" in result.message
    assert world.text() == before


def test_without_internet_nothing_changes_and_the_provider_is_not_blamed(world):
    service, profile = _service_with_relays(1)
    commands.apply_hosts_changes({"Discord": "hosts"})
    world.online = False
    result = commands.apply_hosts_changes({service: profile})
    assert not result.success
    assert "Нет связи с интернетом" in result.message
    assert world.shown() == {"Discord": "hosts"}
    # Выключение связи не требует.
    assert commands.apply_hosts_changes({"Discord": None}).success
    assert world.shown() == {}


def test_hosts_returned_by_an_antivirus_is_named(world, monkeypatch):
    original = world.text()
    write = hosts_module.safe_write_hosts_file

    def write_and_lose(content):
        done = write(content)
        world.path.write_text(original, encoding="utf-8")
        hosts_module.invalidate_hosts_file_cache()
        return done

    monkeypatch.setattr(hosts_module, "safe_write_hosts_file", write_and_lose)
    result = commands.apply_hosts_changes({"Discord": "hosts"})
    assert not result.success
    assert "антивирус" in result.message
    assert world.shown() == {}


def test_unreadable_file_keeps_the_tiles(world, monkeypatch):
    commands.apply_hosts_changes({"Discord": "hosts"})
    monkeypatch.setattr(page_snapshot, "_SNAPSHOT", None)
    monkeypatch.setattr(hosts_module, "safe_read_hosts_file", lambda: None)
    snapshot = page_snapshot.load_page_snapshot()
    assert not snapshot.readable
    assert snapshot.service("Discord").current == "hosts"


def test_choice_that_was_not_saved_is_learned_from_the_block(world):
    commands.apply_hosts_changes({"Discord": "hosts"})
    world.saved.clear()
    assert world.shown() == {"Discord": "hosts"}
    # И не теряется при следующем щелчке.
    commands.apply_hosts_changes({"Rutor": "hosts"})
    assert world.shown() == {"Discord": "hosts", "Rutor": "hosts"}


def test_all_off_forgets_everything_and_removes_the_block(world):
    commands.apply_hosts_changes({"Discord": "hosts", "Rutor": "hosts"})
    result = commands.apply_hosts_changes({"Discord": None, "Rutor": None}, clear=True)
    assert result.success
    assert world.shown() == {}
    assert BEGIN not in world.text()
    assert "127.0.0.1 localhost" in world.text()


def test_every_switch_leaves_a_line_in_the_journal_and_an_event(world):
    service, profile = _service_with_relays(2)
    world.silent = {_relays(service, profile)[0]}
    commands.apply_hosts_changes({service: profile})
    lines = [text for _level, text in world.journal if text.startswith("Hosts, переключение:")]
    assert len(lines) == 1
    assert f"выкл. → {profile}" in lines[0]
    assert "записано" in lines[0] and _relays(service, profile)[0] in lines[0]
    switches = [event for event in world.events if event[1] == "switch"]
    assert [(event[2], event[3]["service"], event[3]["profile"]) for event in switches] == [("partial", service, profile)]
    assert not [text for level, text in world.journal if level == "ERROR"]
