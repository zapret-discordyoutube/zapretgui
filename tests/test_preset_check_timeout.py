"""Проверка пресета (--dry-run) не успела или упала: запуск идёт дальше, а авария движка называет модуль."""

from __future__ import annotations

import subprocess
from types import SimpleNamespace

from reports import public
from settings.mode import ENGINE_WINWS1, ENGINE_WINWS2
from winws_runtime.health import engine_crash
from winws_runtime.runners import zapret1_runner, zapret2_runner
from winws_runtime.runners.preset_runner_support import DRY_RUN_TIMEOUT_S, dry_run_timeout_text


def _late(cmd, **kwargs):
    assert kwargs["timeout"] == DRY_RUN_TIMEOUT_S >= 15
    raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])


def _runner(module, name):
    runner = object.__new__(getattr(module, name))
    runner.winws_exe, runner.work_dir = "winws.exe", "."
    runner._create_startup_info = lambda: None
    runner._get_missing_windows_system_dependencies = lambda: []
    runner.errors = []
    runner._set_last_error = lambda message, notify=True: runner.errors.append(message)
    runner._artifact_for_dry_run_locked = lambda artifact: SimpleNamespace(launch_args=("@x",))
    runner._write_winws1_dry_run_at_config = lambda artifact: "x"
    return runner


def test_a_late_check_does_not_cancel_the_start(monkeypatch):
    said = []
    monkeypatch.setattr(subprocess, "run", _late)
    for module in (zapret1_runner, zapret2_runner):
        monkeypatch.setattr(module, "log", lambda text, level="INFO": said.append(text))
    one = _runner(zapret1_runner, "Winws1StrategyRunner")
    two = _runner(zapret2_runner, "Winws2StrategyRunner")
    assert one._run_preset_dry_run_locked(SimpleNamespace(launch_args=("@x",)))
    assert two._run_preset_dry_run_locked(SimpleNamespace(), "Пресет", preset_switch=False, notify_failure=True)
    assert one.errors == two.errors == []
    assert [ENGINE_WINWS1 in said[0], ENGINE_WINWS2 in said[1]] == [True, True]


def test_the_line_tells_a_busy_computer_from_a_hung_engine():
    text = dry_run_timeout_text(ENGINE_WINWS2)
    assert "запускаем без неё" in text and "процессор занят на" in text


def test_a_random_crash_of_the_check_is_tried_once_more(monkeypatch):
    # 22.0.1.96, de6d: winws2 упал на проверке до первой строки, и человек остался без обхода
    said, reported = [], []
    for module, name in ((zapret1_runner, "Winws1StrategyRunner"), (zapret2_runner, "Winws2StrategyRunner")):
        monkeypatch.setattr(module, "log", lambda text, level="INFO": said.append(text))
        monkeypatch.setattr(module, "report_check_crash", lambda name, code: reported.append(name) or True)
        for answers, passed in (([3221225477, 0], True), ([-1073741819, 0], True), ([3221225477, 3221225477], False)):
            left = list(answers)
            monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=left.pop(0), stdout=b"", stderr=b""))
            runner = _runner(module, name)
            runner._set_runner_state_locked = lambda *a, **k: None
            runner._publish_silent_exit_error = lambda *a, **k: None
            runner._build_silent_exit_message = lambda code: "упал"
            artifact = SimpleNamespace(launch_args=("@x",), preset_path="p.txt")
            args = (artifact,) if module is zapret1_runner else (artifact, "Пресет")
            more = {} if module is zapret1_runner else {"preset_switch": False, "notify_failure": True}
            assert runner._run_preset_dry_run_locked(*args, **more) is passed
            assert not left
    assert sum("проверяем ещё раз" in text for text in said) == 6
    assert len(reported) == 1 + 3  # winws — только если не помогло, winws2 — каждый раз по одному


def test_a_crash_of_the_check_names_the_module(monkeypatch):
    sent = []
    monkeypatch.setattr(engine_crash, "crash_record", lambda name: "Faulting module name: overlay64.dll")
    monkeypatch.setattr(engine_crash, "log", lambda text, level="INFO": sent.append(text))
    monkeypatch.setattr(public, "request_log_upload", lambda trigger, summary=None: sent.append((trigger, summary)))
    started = []
    real = engine_crash.report_engine_crash
    monkeypatch.setattr(engine_crash, "report_engine_crash", lambda *a: started.append(real(*a)))
    assert not engine_crash.report_check_crash("winws2.exe", 1) and not started
    assert engine_crash.report_check_crash("winws2.exe", 3221225477)
    started[0].join(5)
    assert "overlay64.dll" in sent[0]
    assert sent[1] == ("engine", {"preset_check": "winws2.exe", "exit_code": 3221225477})
