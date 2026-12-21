"""События частей программы для автоотчётов (reports.features): запуск пресетов, DNS, hosts."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from reports import features


@pytest.fixture()
def sent(monkeypatch):
    rows = []
    monkeypatch.setattr("reports.public.submit_feature",
                        lambda area, name, result="", *, ms=0.0, **fields: rows.append((area, name, result, fields, ms)))
    monkeypatch.setattr(features, "_last_start", {})
    return rows


BUILTIN = {"preset_path": r"C:\Zapret\Dev\presets\winws1_builtin\Default v1.txt"}
USER = {"preset_path": r"C:\Users\me\Desktop\мой пресет.txt"}


def test_launch_reports_result_preset_and_a_reason_without_numbers_or_paths(sent):
    features.launch("zapret1_mode", BUILTIN, success=False, seconds=1.5, autostart=True,
                    error="Проверка preset для winws не прошла (код 1): A copy of winws is already running")
    features.launch("zapret2_mode", USER, success=True, seconds=0.8)
    assert sent[0] == ("launch", "zapret1_mode", "fail",
                       {"preset": "Default v1", "autostart": True,
                        "reason": "Проверка preset для winws не прошла (код #): A copy of winws is already running"}, 1500.0)
    assert sent[1][:4] == ("launch", "zapret2_mode", "ok", {"preset": "user", "autostart": False})  # own names stay home


def test_a_preset_switch_says_from_to_and_after_how_long(sent):
    features.launch("zapret2_mode", {"preset_path": "C:/Z/presets/winws2_builtin/A.txt"}, success=True, now=1000)
    features.launch("zapret2_mode", {"preset_path": "C:/Z/presets/winws2_builtin/A.txt"}, success=True, now=1010)
    features.launch("zapret2_mode", {"preset_path": "C:/Z/presets/winws2_builtin/B.txt"}, success=True, now=1040)
    switches = [row for row in sent if row[1] == "switch"]
    assert switches == [("launch", "switch", "zapret2_mode",
                         {"from": "zapret2_mode:A", "to": "zapret2_mode:B", "after": "<1m"}, 0.0)]


def test_zapret_dns_result_per_provider(sent):
    features.zapret_dns("адрес не изменился")
    features.zapret_dns("Сервер dns.zapret.moe найден (104.21.15.208, 172.67.164.60), но на запрос DoH не ответил: сервер молчит")
    assert sent[0][:3] == ("dns", "zapret_dns", "same")
    assert sent[1][2:4] == ("fail", {"reason": "DoH не ответил: сервер молчит"})
    features.zapret_dns("Не удалось узнать IP-адреса сервера dns.zapret.moe: имя не находится 1.2.3.4")
    assert sent[2][3]["reason"].startswith("Не удалось узнать IP-адреса") and "1.2.3.4" not in sent[2][3]["reason"]


def test_hosts_check_names_the_services_that_lost_addresses(sent):
    report = SimpleNamespace(network=True, changed=True, dropped={"hosts.youtube": ("1.2.3.4",)}, silent=("hosts.x",),
                             released=())
    features.hosts_check(report, why="startup")
    assert [(r[1], r[2], r[3]) for r in sent] == [
        ("address_check", "changed", {"why": "startup"}),
        ("dropped", "", {"service": "hosts.youtube"}),
        ("silent", "", {"service": "hosts.x"}),
    ]
    features.hosts_check(SimpleNamespace(network=False), why="signal")
    assert sent[-1][1:3] == ("address_check", "offline")
