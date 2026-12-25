"""Журнал только что остановленного оркестратора удаляется с повтором: поток вывода ещё держит файл."""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from orchestra import orchestra_runner as module  # noqa: E402


def _runner(tmp_path):
    runner = object.__new__(module.OrchestraRunner)
    runner.logs_path, runner.current_log_id = str(tmp_path), "1"
    runner.is_running = lambda: False
    (tmp_path / "orchestra_1.log").write_text("x", encoding="utf-8")
    return runner


def _busy(monkeypatch, times):
    real, tries, said = os.remove, [], []

    def remove(path):
        tries.append(path)
        if len(tries) <= times:
            raise PermissionError(13, "занят другим процессом")
        real(path)

    monkeypatch.setattr(module.os, "remove", remove)
    monkeypatch.setattr(module, "LOG_DELETE_PAUSE_S", 0)
    monkeypatch.setattr(module, "log", lambda text, level="INFO": said.append(level))
    return said


def test_a_file_busy_for_a_moment_is_deleted(tmp_path, monkeypatch):
    runner, said = _runner(tmp_path), _busy(monkeypatch, 3)
    assert runner.delete_log("1") is True
    assert said == ["INFO"] and not (tmp_path / "orchestra_1.log").exists()


def test_a_file_that_stays_busy_is_an_error_once(tmp_path, monkeypatch):
    runner, said = _runner(tmp_path), _busy(monkeypatch, 10_000)
    assert runner.delete_log("1") is False
    assert said == ["ERROR"]
