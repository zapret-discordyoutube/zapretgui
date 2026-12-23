"""Easy Anti-Cheat не даёт открыть новые фильтры (0x8032000A, отчёты 22.0.1.85): работающий обход не гасим, а после отказа
включаем его сами, когда игра закрыта."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from app.feature_facades.runtime_parts import RuntimeEvents
from updater import busy
from winws_runtime.health import game_protection, winws_exit_diagnosis
from winws_runtime.runtime import lifecycle_feedback, restart_flow, system_ops
from winws_runtime.runtime.protection_wait import ProtectionWait

REFUSED = "winws2 не запустился. Windows не приняла фильтры (код ошибки 2150760458 / 0x8032000A)"


@pytest.fixture
def eac(monkeypatch):
    state = SimpleNamespace(name="Easy Anti-Cheat")
    monkeypatch.setattr(game_protection, "refusing_protection", lambda: state.name)
    monkeypatch.setattr(game_protection, "suspected_protection", lambda: state.name)
    return state


def _wait_for(check, seconds=3.0):
    until = time.monotonic() + seconds
    while time.monotonic() < until and not check():
        time.sleep(0.01)
    return check()


def test_only_easy_anti_cheat_refuses_filters(monkeypatch):
    monkeypatch.setattr(game_protection, "_may_refuse", lambda: True)
    monkeypatch.setattr(game_protection, "filter_refused", lambda: True)
    for running, answer in ((["Riot Vanguard", "FACEIT"], ""), (["FACEIT", "Easy Anti-Cheat"], "Easy Anti-Cheat")):
        monkeypatch.setattr(game_protection, "_refusing_seen", (0.0, ""))
        monkeypatch.setattr(game_protection, "running_game_protection", lambda found=running: found)
        assert game_protection.refusing_protection() == answer


@pytest.mark.parametrize("code, refused", [(0, False), (0x8032000A, True), (-2144206838, True), (1060, None), (5, None), (None, None)])
def test_windows_itself_is_asked_whether_it_takes_a_filter(monkeypatch, code, refused):
    """Отчёты 22.0.1.86–87: у двух человек на Windows 11 обход запустился при работающем Easy Anti-Cheat."""
    monkeypatch.setattr(system_ops, "probe_new_filter_error", lambda: code)
    monkeypatch.setattr(game_protection, "_may_refuse", lambda: True)
    monkeypatch.setattr(game_protection, "_refusing_seen", (0.0, ""))
    monkeypatch.setattr(game_protection, "running_game_protection", lambda: ["Easy Anti-Cheat"])
    assert game_protection.filter_refused() is refused
    # узнать не удалось — работающий обход бережём, как раньше
    assert game_protection.refusing_protection() == ("" if refused is False else "Easy Anti-Cheat")
    assert game_protection.suspected_protection() == "Easy Anti-Cheat"


def test_the_probe_really_adds_a_filter(monkeypatch):
    """Для «false» WinDivert ничего не добавляет в Windows, и отказа такая проба не увидела бы никогда."""
    asked = []
    monkeypatch.setattr(system_ops, "_load_windivert_dll_runtime", lambda: object())
    monkeypatch.setattr(system_ops, "_probe_windivert_open_runtime", lambda dll, **kw: asked.append(kw) or (False, 0x8032000A))
    assert system_ops.probe_new_filter_error() == 0x8032000A
    assert asked[0]["filter_text"] == b"ip.Protocol == 255" and asked[0]["flags"] & 0x10


def test_windows_10_never_refused(monkeypatch):
    monkeypatch.setattr(game_protection.sys, "platform", "win32")
    monkeypatch.setattr(game_protection.sys, "getwindowsversion", lambda: SimpleNamespace(build=19045), raising=False)
    monkeypatch.setattr(game_protection, "running_game_protection", lambda: ["Easy Anti-Cheat"])
    assert game_protection.refusing_protection() == "" == game_protection.suspected_protection()


@pytest.mark.parametrize("reason, tries", [("Оркестратор завершился сразу (код: 2150760458)", 1), ("нет файла winws2.exe", 2)])
def test_a_refused_orchestrator_hands_over_the_code(reason, tries):
    """До 22.0.1.88 вместо причины шло «Не удалось запустить DPI. Проверьте логи», и ожидание конца игры не начиналось."""
    from winws_runtime.runtime.preset_launch_service import PresetLaunchService

    starts = []
    runner = SimpleNamespace(handoff=False, last_start_error=reason, last_exit_info=None, start=lambda: starts.append(1) and False)
    service = PresetLaunchService.__new__(PresetLaunchService)
    service.launch_method, service.last_error_message = "orchestra", ""
    feature = SimpleNamespace(ensure_runner=lambda: runner)
    service._runtime_feature = SimpleNamespace(dependencies=SimpleNamespace(orchestra_feature=feature))
    assert not service._start_orchestra()
    assert reason in service.last_error_message and len(starts) == tries
    assert game_protection.is_filter_refusal(service.last_error_message) == (tries == 1)


def test_refusal_is_known_by_its_code():
    assert game_protection.is_filter_refusal(REFUSED)
    assert game_protection.is_filter_refusal("Оркестратор завершился сразу после запуска (код: 2150760458, аптайм: 0.3с)")
    assert not game_protection.is_filter_refusal("файл не найден (код 2)")


def test_wait_ends_once_after_two_quiet_checks():
    answers = ["EAC", "EAC", "", "EAC", "", ""]
    ended = threading.Event()
    wait = ProtectionWait(ended.set, running=lambda: answers.pop(0) if answers else "", pause=0.01)
    assert wait.arm() and wait.waiting()
    assert ended.wait(3) and not answers and not wait.waiting()


def test_cancelled_or_needless_wait_does_nothing():
    calls = []
    wait = ProtectionWait(lambda: calls.append(1), running=lambda: "EAC", pause=0.01)
    wait.arm()
    wait.cancel()
    assert not wait.waiting()
    assert not ProtectionWait(lambda: calls.append(1), running=lambda: "", pause=0.01).arm()
    time.sleep(0.05)
    assert calls == []


def _events(phase):
    calls = []
    port = SimpleNamespace(start=lambda: calls.append("start"), restart=lambda: calls.append("restart"))
    events = RuntimeEvents(SimpleNamespace(snapshot=lambda: SimpleNamespace(phase=phase)), command_port=port)
    events.protection_wait = SimpleNamespace(arm=lambda: True, cancel=lambda: None)
    return events, calls


@pytest.mark.parametrize(
    "action, phase, expected",
    [("start", "failed", ["start"]), ("restart", "running", ["restart"]), ("start", "running", []), ("start", "stopped", []),
     ("restart", "stopped", [])],
)
def test_after_the_game_only_the_postponed_thing_happens(action, phase, expected):
    events, calls = _events(phase)
    assert events.wait_for_game_protection(action)
    events.handle_game_protection_ended()
    events.handle_game_protection_ended()
    assert calls == expected


def test_start_after_the_game_is_reported(monkeypatch):
    from app.feature_facades import runtime_parts
    from reports import public

    sent = []
    monkeypatch.setattr(runtime_parts, "_AFTER_GAME_REPORT_S", 0.0)
    monkeypatch.setattr(public, "request_log_upload", lambda trigger, summary: sent.append((trigger, summary)))
    events, _calls = _events("failed")
    events.wait_for_game_protection("start")
    events.handle_game_protection_ended()
    assert _wait_for(lambda: bool(sent))
    assert sent == [("engine", {"moment": "after_game", "phase": "failed"})]


def test_manual_stop_forgets_the_wait():
    events, calls = _events("failed")
    events.wait_for_game_protection("start")
    events.forget_game_protection()
    events.handle_game_protection_ended()
    assert calls == []


def _owner(running=True):
    log = []
    events = SimpleNamespace(wait_for_game_protection=lambda action: log.append(action) or True, forget_game_protection=lambda: None)
    return SimpleNamespace(
        _runtime_feature=SimpleNamespace(events=events),
        _runtime_service=lambda: SimpleNamespace(set_busy=lambda *a: None),
        _runtime_ui_bridge=lambda: None,
        _restart_request_generation=3, _restart_completed_generation=2, _restart_force_stop_generation=0,
        _restart_active_start_generation=0, _restart_target_launch_method="",
        _dpi_start_thread=None, _dpi_stop_thread=None, _presets_switch_thread=None,
        is_running=lambda: running, stop_dpi_async=lambda **k: log.append("stop"), start_dpi_async=lambda **k: log.append("start"),
    ), log


def test_restart_keeps_the_working_engine_while_the_game_runs(eac, monkeypatch):
    monkeypatch.setattr(restart_flow, "set_runtime_owner_status", lambda *a: None)
    owner, log = _owner()
    restart_flow.process_pending_restart_request(owner)
    assert log == ["restart"] and owner._restart_completed_generation == 3
    eac.name = ""
    owner, log = _owner()
    restart_flow.process_pending_restart_request(owner)
    assert log == ["stop"]


def test_only_a_filter_refusal_waits_for_the_game():
    owner, log = _owner()
    assert lifecycle_feedback.wait_for_game_protection(owner, "start", REFUSED)
    assert not lifecycle_feedback.wait_for_game_protection(owner, "start", "Не выбран пресет")
    assert log == ["start"]


def test_update_waits_for_the_end_of_the_game(eac, monkeypatch):
    monkeypatch.setattr(busy, "fullscreen_app_active", lambda: False)
    assert busy.busy_reason() == busy.BUSY_GAME_PROTECTION
    assert busy.activity() == busy.BUSY_FULLSCREEN  # сервер знает только это слово
    eac.name = ""
    assert busy.busy_reason() == ""


def test_the_advice_is_to_close_the_game(eac, monkeypatch):
    monkeypatch.setattr(winws_exit_diagnosis, "describe_windivert_conflict_hint", lambda: "")
    text = winws_exit_diagnosis.diagnose_winws_exit(0x8032000A, "windivert: error opening filter").solution
    assert "Easy Anti-Cheat" in text and "включится сам" in text


def test_orchestrator_change_waits_without_a_restart(eac):
    from orchestra.orchestra_runner import OrchestraRunner

    runner = OrchestraRunner.__new__(OrchestraRunner)
    runner._lifecycle, runner._stopping, runner._stops_waiting = threading.RLock(), False, 0
    said, starts = [], []
    runner._emit = said.append
    runner.is_running = lambda: True
    runner.stop = lambda: starts.append("stop") or True
    runner.start = lambda: starts.append("start") or True
    assert runner.restart() and runner.restart()
    assert starts == [] and len(said) == 1
    runner._game_wait.cancel()
    eac.name = ""
    runner._restart_after_game()
    assert starts == ["stop", "start"]


def test_refused_start_is_repeated_by_itself_after_the_game(eac, monkeypatch):
    """Вся цепочка: отказ при запуске -> ожидание в фоне -> игра закрыта -> сигнал в главный поток -> запуск."""
    from PyQt6.QtCore import QCoreApplication

    from winws_runtime.runtime import protection_wait

    app = QCoreApplication.instance() or QCoreApplication([])
    monkeypatch.setattr(protection_wait.ProtectionWait.__init__, "__kwdefaults__", {"running": None, "pause": 0.02})
    monkeypatch.setattr(lifecycle_feedback, "set_runtime_owner_status", lambda *a: None)
    events, calls = _events("failed")
    events.protection_wait = None
    threads = []
    events.command_port.start = lambda: calls.append("start") or threads.append(threading.current_thread())
    owner, _log = _owner(running=False)
    owner._runtime_feature = SimpleNamespace(events=events)
    owner._mark_runtime_failed = lambda message: None
    owner._presets_switch_requested_generation = owner._presets_switch_completed_generation = 0
    owner._restart_request_generation = owner._restart_completed_generation
    lifecycle_feedback.on_dpi_start_finished(owner, False, REFUSED)
    time.sleep(0.1)
    app.processEvents()
    assert calls == [] and events.protection_wait.waiting()
    eac.name = ""

    def started():
        app.processEvents()
        return bool(calls)

    assert _wait_for(started)
    assert calls == ["start"] and threads == [threading.main_thread()]
