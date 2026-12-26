"""check find / apply / stop: the search for a strategy by a command, from the page and from outside.

Real pieces: the worker of the search, the command, the dispatcher, the adapter of the page. Only the measuring engine and the
switch of Zapret are replaced.
"""

from __future__ import annotations

import json
import os
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication  # noqa: E402

from app.feature_facades.blockcheck import BlockcheckFeature  # noqa: E402
from blockcheck import running_checks  # noqa: E402
from blockcheck.scan_models import StrategyProbeResult, StrategyScanReport  # noqa: E402
from blockcheck.strategy_scan_state import StrategyApplyResult  # noqa: E402
from cli.bus import CommandBus  # noqa: E402
from cli.commands import check as check_commands  # noqa: E402
from cli.core_port import CliCore  # noqa: E402
from cli.dispatcher import Dispatcher  # noqa: E402
from ui.section_commands import BlockcheckCommands  # noqa: E402

_KEPT = {"app": QApplication.instance() or QApplication([])}
SEARCH = "blockcheck.strategy_search.engine.run_strategy_search"


def _probe(name: str, time_ms: float, *, protocol: str = "tcp_https") -> StrategyProbeResult:
    return StrategyProbeResult(
        strategy_name=name, strategy_id=f"id-{name}", strategy_args="--lua-desync=fake", target="rutracker.org", success=True,
        time_ms=time_ms, scan_protocol=protocol, verdict="works", attempts_ok=3, attempts_total=3, apply_lines=(f"--name={name}",),
    )


class Switch:
    """The switch of Zapret: the phase and what was pressed."""

    def __init__(self, phase: str) -> None:
        self.now = phase
        self.pressed: list[str] = []
        self.listeners: list = []

    def phase(self) -> str:
        return self.now

    def is_preparing(self) -> bool:
        return False

    def is_settling(self) -> bool:
        return False

    def start(self) -> None:
        self.pressed.append("start")
        self.now = "running"
        for listener in list(self.listeners):
            listener(SimpleNamespace(launch_phase="running"), {"launch_phase"})


@pytest.fixture
def world(monkeypatch):
    feature = BlockcheckFeature(presets_feature=None, profile_feature=SimpleNamespace(load_fakes_catalog=lambda: None))
    written: list[dict] = []

    def _apply(_self, **row):
        written.append(row)
        return StrategyApplyResult(row["strategy_name"], row["scan_target"], "Default v1.txt", "created")

    monkeypatch.setattr(BlockcheckFeature, "apply_strategy", _apply)
    monkeypatch.setattr(BlockcheckFeature, "start_strategy_scan_run_log", lambda _self, **_kw: SimpleNamespace(path=None))
    monkeypatch.setattr(BlockcheckFeature, "append_strategy_scan_run_log", lambda *_a: None)
    monkeypatch.setattr(BlockcheckFeature, "close_strategy_scan_run_log", lambda *_a: None)
    monkeypatch.setattr("blockcheck.strategy_scan_worker._send_scan_report", lambda _report: None)
    monkeypatch.setattr("blockcheck.strategy_scan_worker.StrategyScanWorker._resolve_companions", lambda _self: ())
    monkeypatch.setattr("settings.dpi.launch_method.get_current_launch_method", lambda default="": "zapret2_mode")
    switch = Switch("running")
    # the real environment switches Zapret off before the first measurement
    monkeypatch.setattr("blockcheck.strategy_scan_worker.StrategyScanWorker._make_environment", lambda _self: setattr(switch, "now", "stopped"))

    def _subscribe(listener, **_kw):
        switch.listeners.append(listener)
        return lambda: switch.listeners.remove(listener)

    ui_state = SimpleNamespace(
        post_to_ui_thread=lambda action: action(), subscribe=_subscribe,
        snapshot=lambda: SimpleNamespace(
            launch_phase=switch.now, launch_running=switch.now == "running", launch_running_since=0.0, launch_last_error="", last_status_message="",
        ),
    )
    runtime = SimpleNamespace(launch_control=switch, shutdown_sync_from_worker=lambda **_kw: None)
    presets = SimpleNamespace(get_selected_source_preset_file_name=lambda _method: "Default v1.txt")
    core = CliCore(presets=presets, profile=None, runtime=runtime, ui_state=ui_state, blockcheck=feature)
    dispatcher = Dispatcher(core)
    check_commands._last_found.clear()
    yield SimpleNamespace(dispatcher=dispatcher, switch=switch, written=written, feature=feature, bus=CommandBus(dispatcher))
    assert running_checks.active() == ()


def _json(world, *args) -> dict:
    code, text = world.dispatcher.execute([*args, "--json"])
    answer = json.loads(text)
    assert answer["code"] == code
    return answer


def _report(*working, **fields) -> StrategyScanReport:
    return StrategyScanReport(target="rutracker.org", total_tested=5, total_available=9, working_strategies=list(working), **fields)


def test_a_search_from_outside_names_what_was_found_and_gives_zapret_back(world) -> None:
    with patch(SEARCH, return_value=_report(_probe("Slow", 400), _probe("Fast", 90))) as search:
        answer = _json(world, "check", "find", "https://rutracker.org/forum", "--mode", "standard", "--from-start")
    request = search.call_args.args[0]
    assert (request.target, request.mode, request.from_start) == ("rutracker.org", "standard", True)
    assert answer["ok"] and answer["data"]["outcome"] == "found"
    assert {row["name"] for row in answer["data"]["strategies"]} == {"Slow", "Fast"}
    assert world.switch.pressed == ["start"]  # it was running before the search
    assert world.written == []  # nothing is written without being asked


def test_zapret_that_was_off_stays_off(world) -> None:
    world.switch.now = "stopped"
    with patch(SEARCH, return_value=_report(_probe("Fast", 90))):
        assert _json(world, "check", "find", "rutracker.org")["ok"]
    assert world.switch.pressed == []


def test_apply_writes_the_fastest_for_the_site_and_for_its_quic(world) -> None:
    found = _report(_probe("Slow", 400), _probe("Fast", 90), _probe("Quick", 50, protocol="udp_quic"))
    with patch(SEARCH, return_value=found):
        answer = _json(world, "check", "find", "rutracker.org", "--apply")
    assert [row["strategy_name"] for row in world.written] == ["Quick", "Fast"]
    assert [row["strategy"] for row in answer["data"]["applied"]] == ["Quick", "Fast"]
    assert world.written[1]["apply_lines"] == ("--name=Fast",)


def test_another_strategy_is_applied_by_its_name_and_only_after_a_search(world) -> None:
    assert _json(world, "check", "apply")["code"] == 1
    with patch(SEARCH, return_value=_report(_probe("Slow", 400), _probe("Fast", 90))):
        _json(world, "check", "find", "rutracker.org")
    assert _json(world, "check", "apply", "slow")["ok"]
    assert [row["strategy_name"] for row in world.written] == ["Slow"]


def test_the_question_of_the_search_is_answered_by_the_switch(world) -> None:
    said = []

    def _search(_request, *, env, events, on_created):
        said.append(events.ask_continue("открывается и так"))
        return _report(baseline_accessible=True)

    with patch(SEARCH, side_effect=_search):
        first = _json(world, "check", "find", "example.org")
        _json(world, "check", "find", "example.org", "--even-if-open")
    assert said == [False, True]
    assert first["ok"] and first["data"]["outcome"] == "open"


def test_nothing_found_is_a_failure_with_the_reason(world) -> None:
    with patch(SEARCH, return_value=_report(cancelled=True, fatal_error="Интернета нет", stop_kind="no_internet")):
        answer = _json(world, "check", "find", "rutracker.org")
    assert answer["code"] == 1 and answer["data"]["outcome"] == "no_internet" and "Интернета нет" in answer["message"]
    assert world.switch.pressed == ["start"]


def test_wrong_words_change_nothing(world) -> None:
    with patch(SEARCH) as search:
        assert _json(world, "check", "find")["code"] == 2
        assert _json(world, "check", "find", "rutracker.org", "--mode", "fast")["code"] == 2
    search.assert_not_called()


def _wait_for(condition) -> None:
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.01)


def _running_search(world, entered, release):
    def _search(request, *, env, events, on_created):
        on_created(SimpleNamespace(cancel=release.set))
        events.strategy_started("Fast", 2, 9)
        entered.set()
        assert release.wait(5)
        return _report(cancelled=True)

    box: list = []

    def _job() -> None:
        with patch(SEARCH, side_effect=_search):
            box.append(_json(world, "check", "find", "rutracker.org"))

    thread = threading.Thread(target=_job)
    thread.start()
    assert entered.wait(5)
    return thread, box


def test_a_running_search_tells_its_step_keeps_others_out_and_stops(world) -> None:
    entered, release = threading.Event(), threading.Event()
    thread, box = _running_search(world, entered, release)
    status = _json(world, "check", "status")["data"]["running"]
    assert status == [{"kind": "find", "target": "rutracker.org", "from_window": False, "strategy": "Fast", "done": 2, "total": 9}]

    world.dispatcher.core.runtime.snapshot = lambda: SimpleNamespace(pid=None)
    code, words = world.dispatcher.execute(["status"])
    assert code == 0 and "Идёт подбор стратегии" in words  # «остановлен» alone would look like a breakdown

    # the page presses its button meanwhile: it gets an ordinary end with the reason, and Zapret is not touched
    restored = []
    page = BlockcheckCommands(world.bus, world.feature)
    worker = page.create_strategy_scan_worker(target="discord.com", shutdown_sync=lambda **_kw: None)
    worker.set_runtime_restore(was_running=True, restore=lambda: restored.append(True))
    ends: list = []
    worker.scan_finished.connect(ends.append)
    with patch("core.background.ui_thread_guard.ensure_background_thread", lambda _what: None):
        worker.run()
    assert len(ends) == 1 and "уже идёт" in ends[0].fatal_error
    assert worker.restore_runtime_if_needed() is False and restored == []

    assert _json(world, "check", "stop")["data"]["stopped"] == 1
    thread.join(5)
    assert box[0]["data"]["outcome"] == "cancelled"
    assert world.switch.pressed == ["start"]


def test_a_start_of_zapret_ends_the_search_and_is_not_repeated_by_it(world) -> None:
    entered, release = threading.Event(), threading.Event()
    thread, _box = _running_search(world, entered, release)
    assert running_checks.stop_given_from_outside() is True
    thread.join(5)
    _wait_for(lambda: not running_checks.active())
    assert running_checks.stop_given_from_outside() is False
    assert world.switch.pressed == []


def test_the_buttons_of_the_page_are_the_same_commands(world) -> None:
    page = BlockcheckCommands(world.bus, world.feature)
    ends: list = []
    with patch("core.background.ui_thread_guard.ensure_background_thread", lambda _what: None):
        worker = page.create_strategy_scan_worker(target="discord.com", shutdown_sync=lambda **_kw: None)
        worker.scan_finished.connect(ends.append)
        with patch(SEARCH, return_value=_report(_probe("Fast", 90))), patch.object(
            check_commands, "_start_again", side_effect=AssertionError("the page gives Zapret back itself")
        ):
            worker.run()
        applied: list = []
        apply_worker = page.create_strategy_apply_worker(
            1, strategy_args="--a", strategy_name="Fast", scan_target="discord.com", scan_protocol="tcp_https", apply_lines=("--b",)
        )
        apply_worker.completed.connect(lambda _request_id, result: applied.append(result))
        apply_worker.run()
    assert [item.strategy_name for item in ends[0].working_strategies] == ["Fast"]
    assert world.written == [
        {"strategy_args": "--a", "strategy_name": "Fast", "scan_target": "discord.com", "scan_protocol": "tcp_https", "apply_lines": ("--b",)}
    ]
    assert applied[0].selected_file_name == "Default v1.txt"


def test_quic_strategy_is_marked_so_that_two_strategies_of_one_site_do_not_look_like_a_repeat():
    text = check_commands._found_text([_probe("Usual", 800.0), _probe("Fast", 200.0, protocol="udp_quic")], "rutracker.org")
    assert "  Fast (QUIC): ответ за 200 мс" in text
    assert "  Usual: ответ за 800 мс" in text


def test_the_check_after_apply_is_a_command_for_the_window_and_for_an_agent(monkeypatch) -> None:
    """Until 22.0.1.120 the window itself went to the network and started a browser after «Применить», with no line in the journal."""
    from blockcheck import strategy_apply_check as after

    asked: list[tuple] = []

    def _check(host, **request):
        asked.append((host, request["restarting"], tuple(request["companions"])))
        return after.ApplyCheck(after.CHECK_OK if host == "open.example" else after.CHECK_FAILED, "нет ответа", ("192.0.2.1",))

    monkeypatch.setattr(after, "run_apply_check", _check)
    monkeypatch.setattr("blockcheck.default_browser.default_browser", lambda: None)
    monkeypatch.setattr("core.background.ui_thread_guard.ensure_background_thread", lambda _what: None)
    monkeypatch.setattr(BlockcheckFeature, "read_strategy_preset_text", lambda _self: "")
    feature = BlockcheckFeature(presets_feature=None, profile_feature=None)
    running = SimpleNamespace(is_running=lambda: True)
    core = CliCore(presets=None, profile=None, runtime=running, ui_state=None, blockcheck=feature)
    bus = CommandBus(Dispatcher(core))

    given: list[str] = []
    real = bus.dispatcher.dispatch
    with patch.object(Dispatcher, "dispatch", lambda _self, args, **call: given.append(" ".join(args)) or real(args, **call)):
        worker = BlockcheckCommands(bus, feature).create_apply_check_worker("open.example", is_running=lambda: True, restarting=True, companions=("cdn.example",))
        seen: list = []
        worker.completed.connect(lambda host, check: seen.append((host, check.code)))
        worker.run()
    assert seen == [("open.example", after.CHECK_OK)] and given == ["check verify -- open.example"] and asked == [("open.example", True, ("cdn.example",))]

    code, text = bus.dispatcher.execute(["check", "verify", "open.example", "--json"])
    assert code == 0 and json.loads(text)["data"]["result"] == after.CHECK_OK
    with patch.object(after, "run_apply_check", lambda host, **_request: after.ApplyCheck(after.CHECK_BROWSER_UNKNOWN, "молчит", ("192.0.2.1",))):
        code, text = bus.dispatcher.execute(["check", "verify", "open.example", "--json"])
    assert code == 0 and json.loads(text)["data"]["result"] == after.CHECK_BROWSER_UNKNOWN  # the site is open, the browser is silent
    code, text = bus.dispatcher.execute(["check", "verify", "closed.example", "--json"])
    assert code == 1 and json.loads(text)["data"]["addresses"] == ["192.0.2.1"]
    running.is_running = lambda: False
    assert bus.dispatcher.execute(["check", "verify", "open.example"])[0] == 1 and bus.dispatcher.execute(["check", "verify"])[0] == 2
