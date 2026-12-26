"""Отказ Windows запустить движок пробуется ещё раз, а причина в журнале настоящая (winws_runtime.runners.engine_spawn)."""

from __future__ import annotations

import subprocess
from types import SimpleNamespace

import pytest

from winws_runtime.health import startup_error_diagnosis as diagnosis
from winws_runtime.runners import engine_spawn


def _refusal(code: int) -> OSError:
    error = PermissionError(13, "Отказано в доступе") if code == 5 else OSError(22, "другая ошибка")
    error.winerror = code
    return error


@pytest.fixture
def windows(monkeypatch):
    """answers: код отказа или None (запустилось); возвращает вызовы, паузы и журнал."""
    seen = SimpleNamespace(calls=0, pauses=[], lines=[], answers=[])

    def popen(cmd, **options):
        seen.calls += 1
        answer = seen.answers.pop(0)
        if answer is not None:
            raise _refusal(answer)
        return SimpleNamespace(pid=7, options=options)

    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(subprocess, "run", popen)
    monkeypatch.setattr(engine_spawn.time, "sleep", seen.pauses.append)
    monkeypatch.setattr(engine_spawn, "log", lambda text, level="INFO": seen.lines.append((level, text)))
    return seen


@pytest.mark.parametrize("start", [engine_spawn.spawn_engine, engine_spawn.run_engine_check])
@pytest.mark.parametrize("code", [5, 32])
def test_a_short_refusal_is_no_failure(windows, code, start):
    windows.answers = [code, None]
    assert start(["C:/Zapret/exe/winws2.exe"], cwd=".").pid == 7
    assert windows.pauses == [0.3] and {level for level, _ in windows.lines} == {"INFO"}
    assert f"код {code}" in windows.lines[0][1] and "с попытки 2" in windows.lines[1][1]


def test_a_lasting_refusal_reaches_the_caller(windows):
    windows.answers = [5, 5, 5]
    with pytest.raises(PermissionError):
        engine_spawn.spawn_engine(["winws2.exe"])
    assert windows.calls == 3


def test_another_error_is_not_repeated(windows):
    windows.answers = [2]
    with pytest.raises(OSError):
        engine_spawn.spawn_engine(["winws2.exe"])
    assert windows.calls == 1 and not windows.lines


@pytest.fixture
def plain_windows(monkeypatch):
    from winws_runtime.health import launch_conflicts

    monkeypatch.setattr(launch_conflicts, "build_launch_conflict_advice", lambda: None)
    monkeypatch.setattr(diagnosis, "_detect_active_antivirus", lambda: "")
    monkeypatch.setattr("platforms.current", lambda: SimpleNamespace(privileges=SimpleNamespace(is_elevated=lambda: True)))
    monkeypatch.setattr(diagnosis, "_check_file_locked", lambda path: "неизвестный процесс")


def test_a_running_engine_is_named_not_an_unknown_process(monkeypatch, plain_windows):
    monkeypatch.setattr(diagnosis, "_check_winws_already_running", lambda: 4321)
    text = diagnosis.diagnose_startup_error(_refusal(5), __file__)
    assert "PID: 4321" in text and "неизвестный процесс" not in text
    assert "Ответ Windows: [Errno 13] Отказано в доступе" in text


def test_a_file_held_by_another_program_is_still_named(monkeypatch, plain_windows):
    monkeypatch.setattr(diagnosis, "_check_winws_already_running", lambda: None)
    assert "неизвестный процесс" in diagnosis.diagnose_startup_error(_refusal(5), __file__)


@pytest.mark.parametrize("holders, words", [
    (["Windows PowerShell (C:\\Windows\\System32\\powershell.exe)", "winws2.exe (C:\\Zapret\\exe\\winws2.exe)"],
     "winws2.exe держит открытым «Windows PowerShell». Закройте эту программу и повторите"),
    (["winws2.exe (C:\\Zapret\\exe\\winws2.exe)"], "чаще всего его проверяет антивирус. Повторите через минуту"),
    ([], "чаще всего его проверяет антивирус. Повторите через минуту"),
])
def test_a_busy_file_is_no_question_of_rights(monkeypatch, plain_windows, holders, words):
    """win10, 22.0.1.125: файл движка держала другая программа, а человеку говорили «нет прав, запустите от администратора»."""
    monkeypatch.setattr("zapret_update.processes.lock_holders", lambda path: holders)
    error = PermissionError(13, "Процесс не может получить доступ к файлу")
    error.winerror = 32
    said = diagnosis.diagnosis_sentence(diagnosis.diagnose_startup_error(error, "C:\\Zapret\\exe\\winws2.exe", only_checking=True))
    assert said.startswith("Файл занят другой программой: ") and words in said
    assert "администратор" not in said and "System32" not in said


def test_the_orchestrator_names_the_antivirus(monkeypatch, plain_windows):
    from orchestra import orchestra_runner

    monkeypatch.setattr(diagnosis, "_detect_active_antivirus", lambda: "Windows Defender")
    runner = object.__new__(orchestra_runner.OrchestraRunner)
    runner.winws_exe = "C:\\Zapret\\exe\\winws2.exe"
    assert runner._start_exception_text(_refusal(225)) == (
        "winws2.exe не запустился. Антивирус не дал запустить файл: Windows Defender принимает winws2.exe за вирус. "
        "Добавьте папку программы в исключения антивируса и запустите обход снова")
    assert runner._start_exception_text(ValueError("x")) == "Ошибка запуска оркестратора: x"


def test_every_starter_uses_the_patient_start():
    from pathlib import Path

    root = Path(engine_spawn.__file__).resolve().parents[2]
    for name in ("winws_runtime/runners/zapret1_runner.py", "winws_runtime/runners/zapret2_runner.py", "orchestra/orchestra_runner.py"):
        text = (root / name).read_text(encoding="utf-8")
        assert "spawn_engine(" in text and "subprocess.Popen(" not in text and "subprocess.run(" not in text, name
