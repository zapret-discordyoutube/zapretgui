"""The pages of a section and zapret-cli end in the same core: a worker of the page runs, the core sees the call.

Real pieces: the adapter of the page, the command, the dispatcher. Only the core behind them is a recorder.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from cli.bus import CommandBus
from cli.core_port import CliCore
from cli.dispatcher import Dispatcher
from cli.model import EXIT_FAILED


_KEPT: dict = {}


class Core:
    """Records every call and gives the prepared answer."""

    def __init__(self, **answers) -> None:
        self.calls: list[tuple] = []
        self._answers = answers

    def __getattr__(self, name: str):
        if name not in self._answers:
            raise AttributeError(name)

        def _call(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            answer = self._answers[name]
            return answer(*args, **kwargs) if callable(answer) else answer

        return _call


def _bus(**sections) -> CommandBus:
    ui_state = SimpleNamespace(post_to_ui_thread=lambda action: action())
    core = CliCore(presets=None, profile=None, runtime=None, ui_state=ui_state, **sections)
    return CommandBus(Dispatcher(core), spawn=lambda job: job())


def _finished(worker) -> list:
    """Runs the worker here and returns what it told the page."""
    said = []
    for name in ("loaded", "completed", "saved", "finished_signal"):
        signal = getattr(worker, name, None)
        if signal is not None:
            signal.connect(lambda *args: said.append(args[-1]))
    worker.failed.connect(lambda _request_id, error: said.append(f"failed: {error}")) if hasattr(worker, "failed") else None
    worker.run()
    return said


# ---- the mode and the switches of the program


def test_the_switches_of_the_program_reach_the_core_with_their_progress() -> None:
    from settings.ui.settings_commands import ProgramSettingsCommands

    def _save(action, value, *, status_callback=None):
        status_callback("идёт")
        return f"{action}={value}"

    snapshot = SimpleNamespace(
        auto_dpi_enabled=True, gui_autostart_enabled=False, tray_close_mode="normal", defender_disabled=False, max_blocked=False,
        russian_state_media_blocked=False,
    )
    core = Core(save_program_setting=_save, is_user_admin=False, load_program_settings_snapshot=snapshot)
    page = ProgramSettingsCommands(_bus(program_settings=core))
    worker = page.create_program_settings_save_worker(1, action="defender_disabled", value=True)
    status = []
    worker.status.connect(lambda _request_id, _action, text: status.append(text))
    assert _finished(worker) == ["defender_disabled=True"] and status == ["идёт"]
    assert _finished(page.create_program_settings_admin_check_worker(1)) == [False]
    assert page.load_program_settings_snapshot() is snapshot


def test_a_new_mode_is_saved_and_then_the_engine_is_switched() -> None:
    from settings.ui.settings_commands import DpiSettingsCommands

    done = []
    mode = Core(
        get_launch_method="zapret2_mode", describe_visibility="вид",
        apply_launch_method=lambda method: done.append(("saved", method)) or method,
    )
    runtime = SimpleNamespace(handle_launch_method_changed=lambda method, **_kwargs: done.append(("engine", method)))
    ui_state = SimpleNamespace(post_to_ui_thread=lambda action: action(), set_last_status_message=None)
    bus = CommandBus(Dispatcher(CliCore(presets=None, profile=None, runtime=runtime, ui_state=ui_state, dpi_settings=mode)), spawn=lambda job: job())
    (result,) = _finished(DpiSettingsCommands(bus).create_dpi_settings_worker(1, action="apply_launch_method", method="zapret1_mode"))
    assert result["launch_method"] == "zapret1_mode" and done == [("saved", "zapret1_mode"), ("engine", "zapret1_mode")]


def test_the_window_follows_a_mode_somebody_else_changed(monkeypatch) -> None:
    from PyQt6.QtWidgets import QApplication

    from app.state_store import MainWindowStateStore
    from ui import window_state_binder

    # kept in the module: an application that dies takes the settings of the widgets with it, and the next test needs them
    app = _KEPT.setdefault("app", QApplication.instance() or QApplication([]))
    mode = ["zapret2_mode"]
    monkeypatch.setattr("settings.dpi.launch_method.get_current_launch_method", lambda default="": mode[0])
    monkeypatch.setattr("ui.window_adapter.send_page_command", lambda *_args, **_kwargs: True)
    store, shown = MainWindowStateStore(), []
    window_state_binder.follow_launch_method(object(), store, after_launch_method_changed=shown.append)
    store.bump_mode_revision()
    app.processEvents()
    assert shown == [], "the same mode rebuilds nothing"
    mode[0] = "zapret1_mode"
    store.bump_mode_revision()
    store.bump_mode_revision()
    app.processEvents()
    assert shown == ["zapret1_mode"]


# ---- telegram proxy


def test_the_proxy_page_and_the_tray_give_commands_and_the_start_takes_every_saved_field() -> None:
    from dataclasses import fields, replace

    from app.feature_facades.telegram_proxy import build_telegram_proxy_feature
    from telegram_proxy.ui.telegram_commands import TelegramProxyCommands

    manager = SimpleNamespace(is_running=False, port=1, calls=[])

    def _start(**config):
        manager.calls.append(("start", config))
        manager.is_running = True
        return True

    def _stop(name):
        manager.calls.append(name)
        manager.is_running = False

    manager.start_proxy = _start
    manager.stop_proxy = lambda: _stop("stop")
    manager._stop_runtime_only = lambda: _stop("quiet stop")
    names = ("port", "mode", "host", "upstream_config", "cloudflare_config", "mtproxy_secret", "dc_endpoint_overrides", "pool_size", "buffer_kb",
             "fake_tls_domain", "proxy_protocol")
    config = SimpleNamespace(**{name: f"saved {name}" for name in names})
    enabled = []
    feature = replace(
        build_telegram_proxy_feature(), get_proxy_manager=lambda: manager, get_start_config=lambda: config, set_enabled=enabled.append,
    )
    assert fields(feature)
    bus = _bus(telegram_proxy=feature)
    page = TelegramProxyCommands(bus, feature)

    assert _finished(page.create_start_worker(manager=manager)) == [True]
    assert manager.calls == [("start", vars(config))]
    page.create_stop_runtime_worker(manager=manager).run()
    page.create_stop_runtime_worker(manager=manager, emit_status=True).run()
    assert manager.calls[1:] == ["quiet stop", "stop"] and enabled == [], "the page remembers «enabled» itself"

    bus.submit("telegram toggle")
    bus.submit("telegram toggle")
    assert enabled == [True, False] and manager.is_running is False


# ---- reports and updates


def test_the_switches_of_reports_and_updates_and_the_journal_button() -> None:
    from ui.section_commands import LogsCommands, UpdaterCommands

    core = Core(
        set_reports_enabled=None, send_log_to_developers=lambda done: done("done", "ZAP-1"), set_auto_update_enabled=None,
        set_update_skipped_version=None, sharing_activity={"a": 1},
    )
    bus = _bus(logs=core, updater=core)
    logs, updater = LogsCommands(bus, core), UpdaterCommands(bus, core)
    logs.set_reports_enabled(False)
    said = []
    logs.send_log_to_developers(lambda *answer: said.append(answer))
    updater.set_auto_update_enabled(True)
    updater.set_update_skipped_version("1.2")
    assert said == [("done", "ZAP-1")] and updater.sharing_activity() == {"a": 1}
    calls = [(name, args) for name, args, _kwargs in core.calls if name != "send_log_to_developers"]
    assert calls == [("set_reports_enabled", (False,)), ("set_auto_update_enabled", (True,)), ("set_update_skipped_version", ("1.2",)), ("sharing_activity", ())]


# ---- the orchestrator


def test_the_orchestrator_tells_a_person_what_each_number_is() -> None:
    from cli.commands.orchestra import _overview_text, _settings_text, _site_text
    from orchestra.control import Overview, Settings, SiteRow

    assert "Сайтов знает: 104, закреплено стратегий: 54" in _overview_text(Overview(True, 104, 54, 0))
    assert "Последняя ошибка: занято" in _overview_text(Overview(False, 0, 0, 0, last_error="занято"))
    text = _settings_text(Settings(3, 2, False, ["a.ru"], ["localhost"], "skip", ["game.exe"]))
    assert "после удач: 3, снимать после неудач: 2" in text and "для всех, кроме: game.exe" in text and "a.ru" in text
    site = _site_text(SiteRow("youtube.com", "tls", "fake", True, False, 17, 1, ("split",), ("chrome.exe",)))
    assert site == "youtube.com  tls  fake · закреплена  удач 17, неудач 1 · запрещено: split · программы: chrome.exe"


def test_the_pages_of_the_orchestrator_read_and_decide_by_commands() -> None:
    from cli.catalog import COMMANDS
    from cli.commands.orchestra import BY_METHOD
    from orchestra.control import OrchestraService
    from orchestra.ui.orchestra_commands import OrchestraCommands

    assert set(BY_METHOD.values()) <= {command.name for command in COMMANDS}
    assert all(callable(getattr(OrchestraService, method, None)) for method in BY_METHOD)
    core = Core(sites=["строка"], pin=False, set_rules=True, whitelist_add=False, version=(1, 2), log_text="текст")
    feature = SimpleNamespace(service=lambda: core, runner="движок")
    page = OrchestraCommands(_bus(orchestra=feature), feature)
    service = page.service()
    assert service.sites() == ["строка"] and service.log_text("7") == "текст" and service.version() == (1, 2) and page.runner == "движок"
    assert service.pin("a.ru", "tls", "стратегия с пробелом") is False and service.set_rules(3, 4) is True
    assert service.whitelist_add("a.ru") is False
    decided = [call[:2] for call in core.calls if call[0] in {"pin", "set_rules", "whitelist_add"}]
    assert decided == [("pin", ("a.ru", "tls", "стратегия с пробелом")), ("set_rules", (3, 4)), ("whitelist_add", ("a.ru",))]


# ---- premium


def test_the_premium_page_gets_the_same_answers_and_a_reset_from_outside_asks_first() -> None:
    from app.state_store import MainWindowStateStore
    from ui.section_commands import PremiumCommands

    core = Core(
        start_pairing=(False, "нет связи", None), test_connection=(True, "сервер отвечает"), request_status_refresh=None, reset_premium_storage=None,
        apply_local_reset=None, is_checker_ready=True,
    )
    store = MainWindowStateStore()
    bus = CommandBus(Dispatcher(CliCore(presets=None, profile=None, runtime=None, ui_state=store, premium=core)), spawn=lambda job: job())
    page = PremiumCommands(bus, core)
    assert page.start_pairing() == (False, "нет связи", None) and page.test_connection() == (True, "сервер отвечает") and page.is_checker_ready()
    page.request_status_refresh(force=True)
    assert core.calls[-1] == ("request_status_refresh", (), {"force": True})
    assert bus.dispatcher.execute(["premium", "reset"])[0] == EXIT_FAILED
    assert "reset_premium_storage" not in [call[0] for call in core.calls]
    assert bus.dispatcher.execute(["premium", "reset", "--yes"])[0] == 0
    assert [call[0] for call in core.calls[-2:]] == ["reset_premium_storage", "apply_local_reset"]
    store.set_subscription(True, 12)
    assert "12" in bus.dispatcher.execute(["premium", "status"])[1]


# ---- edits of presets and profiles


def test_an_edit_of_a_page_goes_through_the_command_and_a_read_does_not() -> None:
    from app.feature_facades.presets import PresetsFeature
    from app.feature_facades.profile import ProfileFeature
    from cli.commands.edits import PRESET_EDITS, PROFILE_EDITS
    from ui.feature_commands import ProfileCommands

    assert all(callable(getattr(ProfileFeature, name)) for name in PROFILE_EDITS)
    assert all(callable(getattr(PresetsFeature, name)) for name in PRESET_EDITS)

    class Profiles(ProfileFeature):
        create_profile_raw_text_save_worker = ProfileFeature.create_profile_raw_text_save_worker

        def update_profile_raw_text(self, *args):
            seen.append(("core", *args))
            return "новый ключ"

        def get_profile_setup(self, *args):
            seen.append(("read", *args))

    seen: list[tuple] = []
    core = Profiles(_presets_feature=None, _app_paths=None)
    ui_state = SimpleNamespace(post_to_ui_thread=lambda action: action())
    dispatcher = Dispatcher(CliCore(presets=None, profile=core, runtime=None, ui_state=ui_state))
    given = []
    real = dispatcher.dispatch
    bus = CommandBus(SimpleNamespace(dispatch=lambda args, **kwargs: (given.append(args), real(args, **kwargs))[1]))
    page = ProfileCommands(bus, core)
    page.create_profile_raw_text_save_worker(1, "zapret2_mode", profile_key="ключ", raw_text="текст").run()
    assert seen[0] == ("core", "zapret2_mode", "ключ", "текст") and {item[0] for item in seen[1:]} == {"read"}, seen
    assert given == [["profile", "edit", "update-profile-raw-text"]]


# ---- hosts


@pytest.fixture
def hosts():
    from hosts.page_snapshot import HostsPageSnapshot, HostsServiceEntry
    from hosts.state import HostsApplyResult, HostsCommandResult, HostsFileText

    services = (
        HostsServiceEntry("ChatGPT", "ai", "", None, ("comss", "xbox"), None),
        HostsServiceEntry("Discord", "direct", "", None, ("hosts",), "hosts"),
    )
    snapshot = HostsPageSnapshot(services=services, dns_profiles=(("comss", "Comss"), ("xbox", "Xbox")), direct_profile="hosts")
    core = Core(
        load_page_snapshot=snapshot,
        peek_page_snapshot=snapshot,
        apply_hosts_changes=HostsApplyResult(success=True, snapshot=snapshot),
        recheck_applied=HostsCommandResult(True, "", changed=True),
        load_hosts_text=HostsFileText("127.0.0.1 localhost\n", "hosts"),
        save_hosts_text=HostsCommandResult(False, "нет прав"),
        restore_hosts_permissions=HostsCommandResult(True),
        open_hosts_file=HostsCommandResult(True, "hosts"),
    )
    return SimpleNamespace(core=core, bus=_bus(hosts=core), snapshot=snapshot)


def test_the_tiles_of_hosts_reach_the_core_as_they_were_pressed(hosts) -> None:
    from hosts.ui.hosts_commands import HostsCommands

    page = HostsCommands(hosts.bus)
    assert page.peek_page_snapshot() is hosts.snapshot
    assert _finished(page.create_snapshot_worker(1)) == [hosts.snapshot]
    changes = {"ChatGPT": "comss", "Discord": None}
    (result,) = _finished(page.create_apply_worker(1, changes, None, False))
    assert result.snapshot is hosts.snapshot
    _finished(page.create_apply_worker(1, {}, False, True))
    _finished(page.create_address_check_worker(1, ("ChatGPT",)))
    assert [call for call in hosts.core.calls if call[0] in {"apply_hosts_changes", "recheck_applied"}] == [
        ("apply_hosts_changes", (changes, None), {"clear": False}),
        ("apply_hosts_changes", ({}, False), {"clear": True}),
        ("recheck_applied", (("ChatGPT",),), {}),
    ]


@pytest.mark.parametrize("success", (True, False))
def test_a_service_without_working_addresses_is_named_and_not_a_crash(hosts, success) -> None:
    """22.0.1.107: ``refused`` is a tuple of names, and the command read it as a dict: people saw an error of the program."""
    from hosts.state import HostsApplyResult
    from hosts.ui.hosts_commands import HostsCommands

    result = HostsApplyResult(success=success, message="Discord: у выбранного профиля сейчас нет рабочих адресов.", refused=("Discord",), snapshot=hosts.snapshot)
    hosts.core._answers["apply_hosts_changes"] = result
    assert _finished(HostsCommands(hosts.bus).create_apply_worker(1, {"Discord": "hosts"}, None, False)) == [result]
    code, text = hosts.bus.dispatcher.execute(["hosts", "on", "Discord", "--json"])
    answer = json.loads(text)
    assert code == (0 if success else 1) and answer["data"]["refused"] == ["Discord"] and "нет рабочих адресов" in answer["message"]


def test_a_refused_write_of_hosts_comes_back_to_the_page_as_the_same_result(hosts) -> None:
    from hosts.ui.hosts_commands import HostsCommands

    text = "# очень длинный текст\n" * 5000
    (result,) = _finished(HostsCommands(hosts.bus).create_file_save_worker(1, text))
    assert (result.success, result.message) == (False, "нет прав")
    assert hosts.core.calls[-1] == ("save_hosts_text", (text,), {})


def test_a_service_is_switched_from_the_console_and_an_unclear_profile_is_asked_for(hosts) -> None:
    run = hosts.bus.dispatcher.execute
    code, text = run(["hosts", "on", "chatgpt"])
    assert code == EXIT_FAILED and "comss, xbox" in text
    assert run(["hosts", "on", "chatgpt", "--profile", "xbox"])[0] == 0
    assert run(["hosts", "off", "discord"])[0] == 0
    applied = [call[1][0] for call in hosts.core.calls if call[0] == "apply_hosts_changes"]
    assert applied == [{"ChatGPT": "xbox"}, {"Discord": None}]


# ---- dns


@pytest.fixture
def dns():
    from dns.adapters import DnsAdapter
    from dns.page_plans import build_provider_dns_apply_result_plan
    from dns.state import CustomServerResult, DnsCommandResult, DnsState

    state = DnsState(
        adapters=(
            DnsAdapter("{eth}", "Ethernet", "Intel", "ethernet", True, True, auto_ipv4=("192.168.0.1",)),
            DnsAdapter("{wifi}", "Wi-Fi", "Realtek", "wifi", True, False),
        ),
        doh_supported=True,
        custom_servers=({"id": "7", "name": "Мой", "ipv4": ["10.0.0.1"], "ipv6": [], "doh": ""},),
    )

    def _apply(**request):
        plan = build_provider_dns_apply_result_plan(
            name=request.get("name", ""), adapter_count=len(request["adapters"]), success_count=len(request["adapters"]), ipv6=[], error="",
        )
        return {"plan": plan, "state": state}

    core = Core(
        load_page_state=state,
        consume_warmed_page_data=state,
        apply_choice=_apply,
        set_doh_enabled=True,
        flush_dns_cache=DnsCommandResult(True),
        delete_custom_server=CustomServerResult(True),
        save_custom_server=lambda server, cancel=None: CustomServerResult(True, server=dict(server)),
        run_dns_poisoning_check=lambda log_callback, should_stop=None: (log_callback("строка"), {"ok": 1})[1],
        run_domain_lookup=lambda target, use_external, on_stage, should_stop: (on_stage("часть"), f"{target} {use_external}")[1],
        is_isp_dns_warning_shown=False,
        mark_isp_dns_warning_shown=True,
        load_past_domain_lookup=lambda path: f"текст {path}",
        find_custom_server=lambda server_id: {"id": server_id},
    )
    return SimpleNamespace(core=core, bus=_bus(dns=core), state=state)


def test_the_tiles_of_dns_reach_the_core(dns) -> None:
    from dns.ui.dns_commands import DnsCommands

    page = DnsCommands(dns.bus)
    assert page.consume_warmed_page_data() is dns.state
    assert _finished(page.create_page_load_worker(1)) == [dns.state]
    request = {"name": "Quad9", "data": {"ipv4": ["9.9.9.9"]}, "ipv6_available": True, "proxy_mode": "", "doh_enabled": None}
    (result,) = _finished(page.create_dns_apply_worker(1, action="provider", adapters=["{eth}"], **request))
    assert result["state"] is dns.state and result["plan"].success_count == 1
    _finished(page.create_dns_apply_worker(1, action="auto", adapters=["{eth}"], **request))
    page.set_doh_enabled(False)
    _finished(page.create_custom_server_worker(1, action="delete", server_id="7"))
    calls = [call for call in dns.core.calls if call[0] not in {"load_page_state", "consume_warmed_page_data"}]
    assert calls == [
        ("apply_choice", (), {"action": "provider", "adapters": ["{eth}"], **request}),
        ("apply_choice", (), {"action": "auto", "adapters": ["{eth}"]}),
        ("set_doh_enabled", (False,), {}),
        ("delete_custom_server", ("7",), {}),
    ]


def test_the_checks_of_dns_keep_their_progress(dns) -> None:
    from dns.ui.dns_commands import DnsCommands

    page = DnsCommands(dns.bus)
    worker = page.create_domain_lookup_worker(1, target="site.ru", use_external=False)
    stages = []
    worker.stage.connect(lambda _request_id, part: stages.append(part))
    assert _finished(worker) == ["site.ru False"] and stages == ["часть"]
    worker = page.create_dns_check_worker(1)
    lines = []
    worker.update_signal.connect(lines.append)
    assert _finished(worker) == [{"ok": 1}] and lines == ["строка"]
    assert page.load_past_domain_lookup("a.json") == "текст a.json"
    assert page.find_custom_server("7") == {"id": "7"}


def test_a_server_is_set_from_the_console_on_the_adapter_with_the_internet(dns) -> None:
    run = dns.bus.dispatcher.execute
    code, text = run(["dns", "set", "quad9", "--json"])
    assert code == 0, text
    _name, _args, request = dns.core.calls[-1]
    assert request["adapters"] == ["{eth}"] and request["name"] == "Quad9" and request["data"]["ipv4"][0] == "9.9.9.9"
    assert "group" not in request["data"]
    assert run(["dns", "set", "мой", "--adapter", "wi-fi"])[0] == 0
    assert dns.core.calls[-1][2]["adapters"] == ["{wifi}"]
    applied = len(dns.core.calls)
    code, text = run(["dns", "set", "НСДИ"])
    assert code == EXIT_FAILED and "--yes" in text
    assert [call[0] for call in dns.core.calls[applied:]] == ["load_page_state"]


def test_status_of_dns_names_what_is_set(dns) -> None:
    code, text = dns.bus.dispatcher.execute(["dns", "status", "--json"])
    data = json.loads(text)["data"]
    assert code == 0 and data["current"]["kind"] == "auto" and data["adapters"][0]["ipv4"] == ["192.168.0.1"]


def test_the_spare_dns_is_shown_and_switched_from_the_console(dns) -> None:
    from dataclasses import replace

    run = dns.bus.dispatcher.execute
    dns.core._answers["set_spare_enabled"] = False
    assert run(["dns", "spare", "off"])[0] == 0 and ("set_spare_enabled", (False,), {}) in dns.core.calls
    assert run(["dns", "spare", "maybe"])[0] != 0
    dns.core._answers["load_page_state"] = replace(dns.state, spare_server="Quad9", spare_since=5.0)
    assert json.loads(run(["dns", "spare", "--json"])[1])["data"] == {"enabled": True, "server": "Quad9", "since": 5.0}
    assert "временно поставила вместо него Quad9" in run(["dns", "status"])[1]


def test_a_crash_of_the_core_reaches_the_page_with_its_own_words(dns) -> None:
    from dns.ui.dns_commands import DnsCommands

    dns.core._answers["apply_choice"] = lambda **_request: (_ for _ in ()).throw(OSError("диск"))
    assert _finished(DnsCommands(dns.bus).create_dns_apply_worker(1, action="auto", adapters=["{eth}"])) == ["failed: диск"]
