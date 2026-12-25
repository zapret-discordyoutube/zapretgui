"""Человек видит причину словами, а не «[WinError 5]» и «No space left on device» (отчёты 22.0.1.88)."""

from __future__ import annotations

import errno
import subprocess
from types import SimpleNamespace

import pytest

from updater.download.contracts import write_error_text
from winws_runtime.health import startup_error_diagnosis as diagnosis
from winws_runtime.runners import zapret1_runner, zapret2_runner

DENIED = PermissionError(13, "Отказано в доступе")


@pytest.fixture
def quiet(monkeypatch):
    from winws_runtime.health import launch_conflicts

    monkeypatch.setattr(launch_conflicts, "build_launch_conflict_advice", lambda: None)
    monkeypatch.setattr(diagnosis, "_detect_active_antivirus", lambda: "Kaspersky")
    monkeypatch.setattr("platforms.current", lambda: SimpleNamespace(privileges=SimpleNamespace(is_elevated=lambda: True)))
    monkeypatch.setattr(diagnosis, "_check_file_locked", lambda path: pytest.fail("прежний движок может работать"))
    monkeypatch.setattr(diagnosis, "_check_winws_already_running", lambda: pytest.fail("прежний движок может работать"))


@pytest.mark.parametrize("module, name, exe", [
    (zapret1_runner, "Winws1StrategyRunner", "winws.exe"),
    (zapret2_runner, "Winws2StrategyRunner", "winws2.exe"),
])
def test_a_check_that_windows_forbids_is_explained(monkeypatch, quiet, module, name, exe):
    def denied(*args, **kwargs):
        raise OSError(5, "[WinError 5] Отказано в доступе")

    runner = object.__new__(getattr(module, name))
    runner.winws_exe, runner.work_dir = f"C:\\Zapret\\exe\\{exe}", "."
    runner._create_startup_info = lambda: None
    runner._get_missing_windows_system_dependencies = lambda: []
    runner._artifact_for_dry_run_locked = lambda artifact: SimpleNamespace(launch_args=("@x",))
    runner._write_winws1_dry_run_at_config = lambda artifact: "x"
    said = []
    runner._set_last_error = lambda message, notify=True: said.append(message)
    monkeypatch.setattr(subprocess, "run", denied)
    args = (SimpleNamespace(),) if exe == "winws.exe" else (SimpleNamespace(), "Пресет")
    extra = {} if exe == "winws.exe" else {"preset_switch": False, "notify_failure": True}
    assert not runner._run_preset_dry_run_locked(*args, **extra)
    assert said == [
        f"{exe} не запустился. Отказано в доступе: Антивирус (Kaspersky) может блокировать {exe}. "
        "Добавьте папку программы в исключения антивируса"
    ]


def test_the_check_does_not_stop_a_working_engine(monkeypatch, quiet):
    monkeypatch.setattr(diagnosis, "_detect_active_antivirus", lambda: "")
    text = diagnosis.diagnose_startup_error(OSError(5, "Отказано в доступе"), __file__, only_checking=True)
    assert diagnosis.diagnosis_sentence(text) == "Отказано в доступе. Добавьте папку программы в исключения антивируса"


@pytest.mark.parametrize("text, sentence", [
    ("", ""),
    ("winws завершился", "winws завершился"),
    ("🚫 ОТКАЗАНО В ДОСТУПЕ\n\n❌ Причина: Программа запущена БЕЗ прав администратора\n   Решение: Закройте программу",
     "Отказано в доступе: Программа запущена БЕЗ прав администратора. Закройте программу"),
])
def test_a_diagnosis_becomes_one_sentence(text, sentence):
    assert diagnosis.diagnosis_sentence(text) == sentence


def test_a_full_disk_is_named(tmp_path):
    text = write_error_text("Не удалось записать файл обновления", OSError(errno.ENOSPC, "No space left on device"), tmp_path)
    assert "не хватает места (свободно " in text and "Освободите место" in text and "No space" not in text
    windows = OSError(22, "Недостаточно места на диске")
    windows.winerror = 112
    assert "Освободите место" in write_error_text("Не удалось сохранить установщик", windows, tmp_path)
    assert write_error_text("Не удалось сохранить установщик", DENIED, tmp_path) == "Не удалось сохранить установщик: Отказано в доступе"


def test_a_file_forbidden_by_windows_itself_is_named_with_the_way_out():
    # Smart App Control: до 22.0.1.108 человек читал «Перезагрузите компьютер», и это не помогало
    error = OSError(22, "Политика управления приложениями заблокировала этот файл")
    error.winerror = 4551
    text = diagnosis.diagnosis_sentence(diagnosis.diagnose_startup_error(error, "C:\\Zapret\\exe\\winws2.exe"))
    assert "Интеллектуальное управление приложениями" in text and "Безопасность Windows" in text
    assert "Перезагрузите" not in text
