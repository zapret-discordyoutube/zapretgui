"""«Exit and stop the bypass» in the middle of something: a start, a restart of Discord. Reports of 22.0.1.107-152."""

from __future__ import annotations

import subprocess
import threading
from types import SimpleNamespace

import pytest

from winws_runtime.runners import engine_spawn


@pytest.fixture
def engine(monkeypatch):
    started: list[list[str]] = []
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **_options: started.append(cmd) or SimpleNamespace(pid=7))
    monkeypatch.setattr(engine_spawn, "_forbidden", False)
    return started


def _stop_and_exit(monkeypatch, on_stop):
    from winws_runtime.runtime import control_workers

    monkeypatch.setattr(control_workers, "shutdown_runtime_sync", lambda **_kwargs: on_stop())
    runtime = SimpleNamespace(objects=SimpleNamespace(runtime_service=SimpleNamespace(snapshot=lambda: SimpleNamespace(launch_method="zapret2_mode"))))
    control_workers.StopAndExitWorker(runtime_feature=runtime).run()


def test_no_engine_starts_after_the_stop_of_the_exit(engine, monkeypatch):
    from utils.unbroken import ProgramCloses

    _stop_and_exit(monkeypatch, lambda: None)
    with pytest.raises(ProgramCloses):
        engine_spawn.spawn_engine(["winws2.exe"])
    assert engine == []


def test_the_stop_waits_for_the_engine_that_is_being_created(engine, monkeypatch):
    creating, go_on = threading.Event(), threading.Event()

    def slow(cmd, **_options):
        creating.set()
        go_on.wait(5)
        engine.append(cmd)
        return SimpleNamespace(pid=7)

    monkeypatch.setattr(subprocess, "Popen", slow)
    seen_by_stop: list[int] = []
    starter = threading.Thread(target=engine_spawn.spawn_engine, args=(["winws2.exe"],))
    starter.start()
    assert creating.wait(5)
    threading.Timer(0.2, go_on.set).start()
    _stop_and_exit(monkeypatch, lambda: seen_by_stop.append(len(engine)))
    starter.join(5)
    assert seen_by_stop == [1], "остановка должна видеть движок, который создавался в этот миг"


def test_a_start_cancelled_by_the_exit_is_no_trouble(monkeypatch):
    from profile.launch_validation import PROGRAM_CLOSES, launch_trouble_level
    from utils.unbroken import ProgramCloses
    from winws_runtime.health import startup_error_diagnosis as diagnosis

    levels: list[str] = []
    monkeypatch.setattr(diagnosis, "log", lambda _text, level="INFO": levels.append(level))
    said = diagnosis.publish_startup_diagnosis(diagnosis.diagnose_startup_error(ProgramCloses(PROGRAM_CLOSES), "winws2.exe"))
    assert said == PROGRAM_CLOSES and levels == ["INFO"]
    assert launch_trouble_level(f"Не удалось запустить оркестратор: Ошибка запуска оркестратора: {said}") == "INFO"


def test_a_start_worker_may_be_cut_only_after_the_stop_of_the_exit(monkeypatch):
    from main.process_exit import _may_cut
    from winws_runtime.runtime.start_workers import PresetLaunchStartWorker

    thread = SimpleNamespace(EXIT_MAY_CUT=PresetLaunchStartWorker.EXIT_MAY_CUT)
    monkeypatch.setattr(engine_spawn, "_forbidden", False)
    assert not _may_cut(thread)
    monkeypatch.setattr(engine_spawn, "_forbidden", True)
    assert _may_cut(thread)


class _Discord:
    def __init__(self) -> None:
        self.closed = False
        self.scans = 0

    def scan(self):
        self.scans += 1
        return SimpleNamespace(processes=[] if self.closed else [SimpleNamespace(terminate=lambda: setattr(self, "closed", True))])


def _restart(discord, opened, pause):
    from discord.discord import DiscordRestartService

    locator = SimpleNamespace(find_discord_path=lambda _snapshot: "Discord.exe")
    return DiscordRestartService(scanner=discord, locator=locator, runner=opened.append, sleep=pause, status_callback=lambda _t: None,
                                 log_func=lambda *_a, **_k: None).restart_once()


def test_the_exit_waits_until_discord_is_open_again(monkeypatch):
    from utils import unbroken

    monkeypatch.setattr(unbroken, "_closed", False)
    discord, opened, closed = _Discord(), [], threading.Event()

    def pause(_seconds):
        closed.set()
        threading.Event().wait(0.1)

    worker = threading.Thread(target=_restart, args=(discord, opened, pause))
    worker.start()
    assert closed.wait(5)
    cut, _waited = unbroken.close(5)
    assert (cut, opened) == ([], ["Discord.exe"])
    worker.join(5)


def test_discord_is_left_alone_when_the_program_already_closes(monkeypatch):
    from utils import unbroken

    monkeypatch.setattr(unbroken, "_closed", True)
    discord, opened = _Discord(), []
    assert _restart(discord, opened, lambda _s: None) is False
    assert not discord.closed and opened == []


@pytest.mark.parametrize("code, winerror", [(28, None), (22, 112), (22, 39)])
def test_a_full_disk_is_named_and_not_cured_by_a_reboot(monkeypatch, code, winerror):
    from winws_runtime.health import startup_error_diagnosis as diagnosis

    monkeypatch.setattr(diagnosis.shutil, "disk_usage", lambda _path: SimpleNamespace(free=3 * 1024 ** 2))
    error = OSError(code, "No space left on device")
    error.winerror = winerror
    said = diagnosis.diagnosis_sentence(diagnosis.diagnose_startup_error(error, __file__))
    assert "кончилось место" in said and "свободно 3 МБ" in said and "Освободите место" in said
    assert "ерезагру" not in said


def test_a_start_cancelled_by_the_exit_shows_nothing(monkeypatch):
    """win10, 22.0.1.153: the exit during a start left three warnings and an error in the report database."""
    from profile.launch_validation import PROGRAM_CLOSES
    from winws_runtime.runtime import lifecycle_feedback as feedback

    lines: list[tuple[str, str]] = []
    monkeypatch.setattr(feedback, "log", lambda text, level="INFO": lines.append((level, text)))
    monkeypatch.setattr(feedback, "show_launch_error_top", lambda *_args: pytest.fail("уведомление об ошибке"))
    stopped: list[bool] = []
    owner = SimpleNamespace(
        _restart_active_start_generation=0, _restart_request_generation=0, _restart_completed_generation=0, _restart_target_launch_method="",
        _presets_switch_requested_generation=0, _presets_switch_completed_generation=0,
        _runtime_service=lambda: SimpleNamespace(set_busy=lambda *_args: None), _mark_runtime_stopped=lambda: stopped.append(True))
    feedback.on_dpi_start_finished(owner, False, PROGRAM_CLOSES)
    assert stopped == [True] and lines == [("INFO", PROGRAM_CLOSES)]


def test_the_orchestrator_stopped_by_the_exit_is_no_error(monkeypatch):
    from profile.launch_validation import PROGRAM_CLOSES
    from winws_runtime.runtime import preset_launch_service as module

    monkeypatch.setattr(engine_spawn, "_forbidden", True)
    lines: list[tuple[str, str]] = []
    monkeypatch.setattr(module, "log", lambda text, level="INFO": lines.append((level, text)))
    service = object.__new__(module.PresetLaunchService)
    runner = SimpleNamespace(handoff=False, start=lambda: False, last_start_error="")
    service._runtime_feature = SimpleNamespace(dependencies=SimpleNamespace(orchestra_feature=SimpleNamespace(ensure_runner=lambda: runner)))
    assert service._start_orchestra() is False
    assert service.last_error_message == PROGRAM_CLOSES and {level for level, _ in lines} == {"INFO"}
