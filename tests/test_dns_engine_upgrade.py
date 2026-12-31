"""Windows 11: a server set through the encryption of Windows goes through the built-in engine (owner 31.12.2026)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from dns import engine_upgrade
from dns.adapters import DnsAdapter
from dns.apply_choice import DnsApply
from dns.dns_providers import DNS_PROVIDERS
from dns.state import DnsCommandResult, DnsState

QUAD9 = next(group["Quad9"] for group in DNS_PROVIDERS.values() if "Quad9" in group)
ZAPRET = next(group["Zapret DNS"] for group in DNS_PROVIDERS.values() if "Zapret DNS" in group)


def _state(*servers, **more) -> DnsState:
    adapters = tuple(DnsAdapter(f"{{{i}}}", f"Ethernet {i}", "", "ethernet", True, True, static_ipv4=tuple(item)) for i, item in enumerate(servers))
    return DnsState(adapters=adapters, doh_supported=True, **more)


@pytest.fixture(autouse=True)
def engine(monkeypatch):
    monkeypatch.setattr("dns.local_proxy.available", lambda system=None: True)


def _upgrade(state, *, tried="", after="Quad9"):
    asked, remembered = [], []

    def apply(**request):
        asked.append(request)
        return {"state": SimpleNamespace(local_proxy_server=after)}

    return engine_upgrade.upgrade(load_state=lambda: state, apply=apply, tried=tried, remember=remembered.append), asked, remembered


def test_the_same_server_goes_through_the_engine():
    done, asked, remembered = _upgrade(_state(QUAD9["ipv4"]))
    assert done == "Quad9" and remembered == ["Quad9"]
    assert (asked[0]["name"], asked[0]["adapters"], asked[0]["proxy_mode"]) == ("Quad9", ["{0}"], "doh")


def test_one_attempt_for_a_server_and_only_when_there_is_one():
    assert _upgrade(_state(QUAD9["ipv4"]), tried="Quad9")[1] == []
    assert _upgrade(_state(QUAD9["ipv4"], ZAPRET["ipv4"]))[1] == [], "движок один на всех"
    assert _upgrade(_state(()))[1] == [] and _upgrade(_state(QUAD9["ipv4"], doh_enabled=False))[1] == []
    assert _upgrade(_state(("127.0.0.1",), local_proxy_mode="dnscrypt"))[1] == []
    assert _upgrade(_state(QUAD9["ipv4"]), after="")[0] == "", "не вышло — остался прежний путь"


@pytest.mark.parametrize("windows_doh, data, written", [(True, ZAPRET, True), (False, ZAPRET, False), (True, QUAD9, True)])
def test_windows_11_encrypts_itself_when_the_engine_refuses(windows_doh, data, written):
    applied = []

    def apply_dns(guids, ipv4, _ipv6):
        applied.append(ipv4)
        return DnsCommandResult(success=True, affected_count=1, total_count=1)

    result = DnsApply(
        action="provider", adapters=["{E}"], name="X", data=dict(data), proxy_mode="doh", windows_doh=windows_doh, apply_dns=apply_dns,
        reset_to_auto=lambda _g: None, load_state=DnsState, start_local_proxy=lambda *_a, **_k: DnsCommandResult(success=False, message="порт 53 занят"),
        stop_local_proxy_if_unused=lambda: None, lookup_doh_name=lambda _h: [], engine_rejects=lambda *_a: pytest.fail("спрашивать незачем"),
    ).execute()
    assert bool(applied) is written
    if written:
        assert applied[0] == list(data["ipv4"]) and "без шифрования" not in str(result["plan"])
