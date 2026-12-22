"""Код 2 / 3 от WinDivert: служба драйвера указывает на файл, которого уже нет (отчёты 2026-12-22).

Воспроизведено на Windows 10: служба Monkey осталась от удалённой копии программы — winws2 падал с «The system cannot
find the file specified» при каждом запуске, хотя свой Monkey64.sys лежал на месте. Удаление записи лечит сразу."""

from __future__ import annotations

import os
from unittest import mock

import pytest

from config.runtime_layout import ApplicationPaths
from winws_runtime.engine import driver, winapi
from winws_runtime.health import windivert_auto_fix, windivert_diagnostics, winws_exit_diagnosis
from winws_runtime.health.winws_exit_diagnosis import diagnose_winws_exit, format_winws_exit_diagnosis

NOT_FOUND = "windivert: error opening filter: The system cannot find the file specified."
NO_FOLDER = "windivert: error opening filter: The system cannot find the path specified."


class Scm:
    def __init__(self, *services):
        self.services = {info.name: info for info in services}
        self.deleted = []

    def query_service(self, name):
        return self.services.get(name)

    def delete_service(self, name):
        self.deleted.append(name)
        return self.services.pop(name, None) is not None


@pytest.fixture
def scm(monkeypatch):
    fake = Scm()
    monkeypatch.setattr(winapi, "query_service", fake.query_service)
    monkeypatch.setattr(winapi, "delete_service", fake.delete_service)
    return fake


def _entry(path, name="Monkey", state=winapi.SERVICE_STOPPED, start=winapi.SERVICE_DEMAND_START):
    return winapi.ServiceInfo(name, state, start, "\\??\\" + str(path))


def test_an_entry_whose_file_is_gone_is_removed_before_the_start(scm, tmp_path):
    scm.services["Monkey"] = _entry(tmp_path / "old" / "Monkey64.sys")
    assert driver.ensure_driver_startable(own_roots=[str(tmp_path)]).ok
    assert scm.deleted == ["Monkey"]


def test_an_entry_with_a_living_file_is_left_alone(scm, tmp_path):
    living = tmp_path / "Monkey64.sys"
    living.write_bytes(b"driver")
    scm.services["Monkey"] = _entry(living)
    assert driver.ensure_driver_startable(own_roots=[str(tmp_path)]).ok
    assert scm.deleted == []


@pytest.mark.parametrize("entry", [
    _entry("/no/such/Monkey64.sys", state=winapi.SERVICE_RUNNING, start=winapi.SERVICE_DISABLED),  # a loaded driver
    _entry("/no/such/WinDivert64.sys", name="WinDivert"),                                          # another program
])
def test_a_running_driver_and_foreign_names_are_never_removed(scm, entry):
    scm.services[entry.name] = entry
    driver.ensure_driver_startable(own_roots=["/zapret"], wait_seconds=0)
    assert scm.deleted == []


def test_unable_to_check_does_not_mean_missing(scm, monkeypatch):
    scm.services["Monkey"] = _entry("/closed/Monkey64.sys")
    monkeypatch.setattr(driver.os, "stat", mock.Mock(side_effect=PermissionError(5, "denied")))
    assert driver.remove_orphaned_driver_entry() == "" and scm.deleted == []


def test_a_refused_removal_does_not_stop_the_start(scm, monkeypatch):
    scm.services["Monkey"] = _entry("/no/such/Monkey64.sys")
    monkeypatch.setattr(winapi, "delete_service", mock.Mock(side_effect=winapi.WinApiError("DeleteService", 5)))
    assert driver.ensure_driver_startable(own_roots=["/zapret"], wait_seconds=0).ok


def test_the_path_of_the_entry_is_read_like_windows_does(monkeypatch):
    monkeypatch.setenv("SystemRoot", r"C:\Windows")
    assert driver.driver_file_on_disk('"\\??\\C:\\Zapret\\exe\\Monkey64.sys"') == r"C:\Zapret\exe\Monkey64.sys"
    assert driver.driver_file_on_disk(r"\SystemRoot\System32\drivers\a.sys") == r"C:\Windows\System32\drivers\a.sys"
    assert driver.driver_file_on_disk(r"System32\drivers\a.sys") == r"C:\Windows\System32\drivers\a.sys"


@pytest.fixture
def program(tmp_path, monkeypatch):
    (tmp_path / "exe").mkdir()
    for name in ("WinDivert.dll", "Monkey64.sys"):
        (tmp_path / "exe" / name).write_bytes(b"x")
    paths = ApplicationPaths.from_root(tmp_path)
    monkeypatch.setattr(winws_exit_diagnosis, "APPLICATION_PATHS", paths)
    monkeypatch.setattr("config.runtime_layout.APPLICATION_PATHS", paths)
    monkeypatch.setattr(winws_exit_diagnosis, "_detect_active_antivirus", lambda: "Kaspersky")
    monkeypatch.setattr(windivert_auto_fix, "foreign_own_driver_service", lambda: "")
    return tmp_path


@pytest.mark.parametrize("code, text", [(2, NOT_FOUND), (3, NO_FOLDER)])
def test_the_service_of_another_copy_is_named_and_fixed_by_itself(program, monkeypatch, code, text):
    monkeypatch.setattr(windivert_auto_fix, "foreign_own_driver_service", lambda: r"C:\Old\exe\Monkey64.sys")
    diagnosis = diagnose_winws_exit(code, text)
    assert diagnosis.auto_fix == "reset_driver_service" and r"C:\Old\exe\Monkey64.sys" in diagnosis.cause


def test_a_missing_driver_file_is_named(program):
    (program / "exe" / "Monkey64.sys").unlink()
    message = format_winws_exit_diagnosis(diagnose_winws_exit(2, NOT_FOUND), exe_name="winws2")
    assert "нет файла" in message and "Monkey64.sys" in message and str(program) in message


def test_a_file_in_place_blames_the_antivirus_only_as_a_guess(program):
    diagnosis = diagnose_winws_exit(2, NOT_FOUND)
    message = format_winws_exit_diagnosis(diagnosis, exe_name="winws2")
    assert "Kaspersky" in message and "Возможно" in message and "Найдена причина" not in message
    # раньше под «Что сделать» стояла английская строка движка
    assert "error opening filter" not in message and "исключения" in diagnosis.solution


def test_code_2_without_windivert_is_not_a_driver_story():
    assert diagnose_winws_exit(2, "cannot access hostlist file") is None


def test_the_log_line_tells_the_three_causes_apart(program, scm, tmp_path):
    with mock.patch("winws_runtime.health.antivirus_detection._detect_active_antivirus", return_value="Kaspersky"):
        assert "служб драйвера нет" in windivert_diagnostics.driver_facts_line()
        scm.services["Monkey"] = _entry(tmp_path / "old" / "Monkey64.sys")
        line = windivert_diagnostics.driver_facts_line()
        assert "файла нет" in line and "Monkey64.sys: читается, 1 Б" in line and "антивирус: Kaspersky" in line
        os.unlink(program / "exe" / "Monkey64.sys")
        assert "Monkey64.sys: не читается" in windivert_diagnostics.driver_facts_line()
