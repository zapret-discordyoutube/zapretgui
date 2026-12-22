"""Работающая защита игр: факт для журнала и подсказка при отказе 0x8032000A; своя папка — не чужая."""

from types import SimpleNamespace

import pytest

from winws_runtime.engine import winapi
from winws_runtime.health import game_protection, launch_conflicts, windivert_diagnostics, winws_exit_diagnosis

_BUSY = "windivert: error opening filter: The object is referenced by other objects so cannot be deleted."
_GONE = "windivert: error opening filter: A device which does not exist was specified."


@pytest.fixture
def services(monkeypatch):
    states = {}
    monkeypatch.setattr(winapi, "query_service", lambda name: SimpleNamespace(state=states[name]) if name in states else None)
    return states


def test_only_running_protection_is_named_once(services):
    services.update({"vgk": winapi.SERVICE_RUNNING, "vgc": winapi.SERVICE_RUNNING, "BEService": winapi.SERVICE_STOPPED})
    assert game_protection.running_game_protection() == ["Riot Vanguard"]


def test_unreadable_services_give_nothing(monkeypatch):
    def fail(name):
        raise winapi.WinApiError("OpenSCManagerW", 5)

    monkeypatch.setattr(winapi, "query_service", fail)
    assert game_protection.running_game_protection() == []


def test_refused_filters_name_the_protection_as_a_guess(services, monkeypatch):
    monkeypatch.setattr(winws_exit_diagnosis, "describe_windivert_conflict_hint", lambda: "")
    services["EasyAntiCheat_EOS"] = winapi.SERVICE_RUNNING
    solution = winws_exit_diagnosis.diagnose_winws_exit(0x8032000A, _BUSY).solution
    assert "Easy Anti-Cheat" in solution and "возможно" in solution


def test_found_program_comes_before_the_guess(services, monkeypatch):
    monkeypatch.setattr(winws_exit_diagnosis, "describe_windivert_conflict_hint", lambda: "Возможный конфликт: winws.exe")
    services["vgk"] = winapi.SERVICE_RUNNING
    solution = winws_exit_diagnosis.diagnose_winws_exit(0x8032000A, _BUSY).solution
    assert solution.startswith("Возможный конфликт: winws.exe") and "Vanguard" not in solution


def test_code_433_is_explained_and_names_the_other_program(monkeypatch):
    monkeypatch.setattr(winws_exit_diagnosis, "describe_windivert_conflict_hint", lambda: "Возможный конфликт: winws.exe")
    diagnosis = winws_exit_diagnosis.diagnose_winws_exit(433, _GONE)
    assert diagnosis.cause == windivert_diagnostics.WINDIVERT_ERROR_TABLE[433].cause
    assert "winws.exe" in diagnosis.solution and "device which" not in diagnosis.solution


def test_own_folder_is_own_without_any_runner(monkeypatch):
    """Оркестратор раннеров не создаёт: до 22.0.1.85 собственный драйвер назывался чужим."""
    monkeypatch.setattr(launch_conflicts, "_OWN_WINDIVERT_DIRS", set())
    monkeypatch.setattr(launch_conflicts, "APPLICATION_PATHS", SimpleNamespace(root="C:\\Zapret\\Dev"))
    assert launch_conflicts._is_own_path("C:\\Zapret\\Dev\\exe\\Monkey64.sys")
    assert not launch_conflicts._is_own_path("C:\\Other\\exe\\Monkey64.sys")
