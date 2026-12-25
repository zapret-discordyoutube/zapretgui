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


def test_a_crash_of_the_core_reaches_the_page_with_its_own_words(dns) -> None:
    from dns.ui.dns_commands import DnsCommands

    dns.core._answers["apply_choice"] = lambda **_request: (_ for _ in ()).throw(OSError("диск"))
    assert _finished(DnsCommands(dns.bus).create_dns_apply_worker(1, action="auto", adapters=["{eth}"])) == ["failed: диск"]
