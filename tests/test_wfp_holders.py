"""Строка «кто держит фильтры WinDivert»: 0x8032000A в отчётах 2026-12-22 не проходила сама, а причины видно не было."""

from __future__ import annotations

from unittest import mock

from winws_runtime.health import windivert_diagnostics, wfp_holders


def _item(name: str) -> str:
    return f"<item><displayData><name>{name}</name><description/></displayData></item>"


def test_leftover_filters_are_counted_and_named():
    text = _item("Teredo") + _item("WinDivert") + "".join(
        _item(f"WinDivert2.2_{kind}") for kind in (
            "SubLayerInboundNetworkIPv4", "SubLayerOutboundNetworkIPv4", "CalloutOutboundNetworkIPv4",
            "FilterOutboundNetworkIPv4", "FilterOutboundNetworkIPv4", "FilterInboundNetworkIPv4"))
    line = wfp_holders.describe_state(text)
    assert "фильтров 3, обработчиков 1, подслоёв 2" in line
    assert "InboundNetworkIPv4, OutboundNetworkIPv4×2" in line and "версии" not in line


def test_two_copies_of_the_driver_are_seen():
    line = wfp_holders.describe_state(_item("WinDivert2.2_SubLayerA") + _item("WinDivert1.4_SubLayerA"))
    assert "версии 1.4, 2.2" in line


def test_nothing_of_windivert():
    assert wfp_holders.describe_state(_item("Teredo")) == "объектов WinDivert в Windows нет"


def test_a_session_of_a_dead_process_is_visible():
    names = {10: "winws2.exe", 20: "процесса уже нет"}
    line = wfp_holders.describe_sessions([(10, True, ""), (10, True, ""), (20, False, "Teredo")], names.get)
    assert "winws2.exe (PID 10, драйвер)×2" in line and "процесса уже нет (PID 20, Teredo)" in line


def test_one_half_failing_leaves_the_other():
    with mock.patch.object(wfp_holders.sys, "platform", "win32"), \
            mock.patch.object(wfp_holders, "_state_text", return_value=""), \
            mock.patch.object(wfp_holders, "_dynamic_sessions", side_effect=OSError("нет")):
        wfp_holders._dynamic_sessions.__name__ = "_dynamic_sessions"
        line = wfp_holders.wfp_holders_facts()
    assert "объектов WinDivert в Windows нет" in line and "dynamic_sessions: не удалось узнать" in line


def test_the_driver_line_carries_it():
    with mock.patch.object(wfp_holders, "wfp_holders_facts", return_value="WinDivert в Windows: фильтров 1"):
        assert "фильтров 1" in windivert_diagnostics.driver_facts_line()
