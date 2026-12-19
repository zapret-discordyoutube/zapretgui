"""Код 1275 «драйвер заблокирован»: программа сама убирает чужую службу драйвера, а список блокировки уязвимых
драйверов выключает по кнопке «Исправить» (владелец 2026-12-19)."""

from __future__ import annotations

from unittest import mock

from winws_runtime.health import windivert_auto_fix
from winws_runtime.health.winws_exit_diagnosis import diagnose_winws_exit


def test_a_service_left_by_another_copy_is_removed_by_itself():
    with mock.patch.object(windivert_auto_fix, "foreign_own_driver_service", return_value=r"c:\old\monkey64.sys"):
        diagnosis = diagnose_winws_exit(1275, "")
    assert diagnosis.auto_fix == "reset_driver_service" and r"c:\old\monkey64.sys" in diagnosis.cause
    from winws_runtime.runners.runner_base import _SAFE_WINDIVERT_AUTOFIX_ACTIONS

    assert "reset_driver_service" in _SAFE_WINDIVERT_AUTOFIX_ACTIONS        # retried at once, no button needed
    assert "driver_blocklist_off" not in _SAFE_WINDIVERT_AUTOFIX_ACTIONS    # a security setting: only by the button


def test_otherwise_the_button_turns_the_blocklist_off():
    with mock.patch.object(windivert_auto_fix, "foreign_own_driver_service", return_value=""):
        diagnosis = diagnose_winws_exit(1275, "")
    assert diagnosis.auto_fix == "driver_blocklist_off" and "Исправить" in diagnosis.solution
    calls = []
    with mock.patch.object(windivert_auto_fix.subprocess, "run", side_effect=lambda cmd, **kw: calls.append(cmd) or mock.Mock(returncode=0, stdout="", stderr="")):
        ok, message = windivert_auto_fix.execute_windivert_auto_fix("driver_blocklist_off")
    assert ok and "Перезагрузите компьютер" in message
    assert calls[0][:2] == ["reg", "add"] and "VulnerableDriverBlocklistEnable" in calls[0] and calls[0][-2:] == ["0", "/f"]
    assert calls[0][2] == r"HKLM\SYSTEM\CurrentControlSet\Control\CI\Config"


def test_the_service_is_stopped_and_deleted():
    calls = []
    with mock.patch.object(windivert_auto_fix, "foreign_own_driver_service", return_value=r"c:\old\monkey64.sys"), \
            mock.patch.object(windivert_auto_fix.subprocess, "run", side_effect=lambda cmd, **kw: calls.append(cmd) or mock.Mock(returncode=0, stdout="", stderr="")):
        ok, message = windivert_auto_fix.execute_windivert_auto_fix("reset_driver_service")
    assert ok and calls == [["sc", "stop", "Monkey"], ["sc", "delete", "Monkey"]]
    with mock.patch.object(windivert_auto_fix, "foreign_own_driver_service", return_value=""):
        ok, _ = windivert_auto_fix.execute_windivert_auto_fix("reset_driver_service")
    assert not ok
