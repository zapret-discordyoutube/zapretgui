"""The commands themselves: the same dispatcher answers zapret-cli and the buttons of the window."""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace

import pytest

from app.state_store import AppUiState, MainWindowStateStore
from cli import catalog
from cli.commands import launch
from cli.core_port import CliCore
from cli.dispatcher import Dispatcher
from cli.model import EXIT_FAILED, EXIT_OK, EXIT_TIMEOUT, EXIT_USAGE

PRESETS = ("Default v1.txt", "Default v1 (game filter).txt", "YouTube.txt")


class FakeControl:
    """The switch of the core; ``script`` is the phases it goes through."""

    def __init__(self, store) -> None:
        self.store = store
        self.calls: list[str] = []
        self.settling = lambda: False
        self.script: dict[str, list[str]] = {
            "start": ["starting", "running"],
            "stop": ["stopping", "stopped"],
            "restart": ["stopping", "stopped", "starting", "running"],
        }

    def phase(self) -> str:
        return self.store.snapshot().launch_phase

    def is_preparing(self) -> bool:
        return False

    def is_settling(self) -> bool:
        return self.settling()

    def _play(self, name: str) -> None:
        self.calls.append(name)
        for phase in self.script[name]:
            self.store.update(launch_phase=phase, launch_running=phase == "running")

    def start(self) -> None:
        self._play("start")

    def stop(self) -> None:
        self._play("stop")

    def restart(self) -> None:
        self._play("restart")

    def exit_program(self, *, stop_dpi: bool) -> None:
        self.calls.append(f"exit stop={stop_dpi}")


class FakePresets:
    def __init__(self) -> None:
        self.selected = PRESETS[0]

    def list_preset_manifests(self, _method):
        return [SimpleNamespace(file_name=name, name=name[:-4], kind="builtin") for name in PRESETS]

    def get_selected_source_preset_file_name(self, _method) -> str:
        return self.selected

    def read_preset_source_by_file_name(self, _method, file_name) -> str:
        return f"# {file_name}"

    def choose_preset(self, _method, file_name):
        already = file_name == self.selected
        self.selected = file_name
        return file_name, already


class FakeProfiles:
    def __init__(self) -> None:
        self.enabled = {"YouTube TCP": True, "Discord": False}
        self.outside = ["Signal"]
        self.calls: list[tuple] = []

    def list_profiles(self, _method):
        items = tuple(
            SimpleNamespace(key=f"key:{name}", display_name=name, profile_name=name, enabled=on, in_preset=True, strategy_name="s1", strategy_id="s1")
            for name, on in self.enabled.items()
        ) + tuple(
            SimpleNamespace(key=f"template:{name}", display_name=name, profile_name=name, enabled=False, in_preset=False, strategy_name="", strategy_id="")
            for name in self.outside
        )
        return SimpleNamespace(items=items, selected_preset_file_name=PRESETS[0])

    def set_profile_enabled(self, method, key, enabled, *, filter_kind="", filter_value=""):
        self.calls.append((method, key, enabled, filter_kind, filter_value))
        name = key.removeprefix("key:")
        if key.startswith("template:") and enabled:
            name = key.removeprefix("template:")
            self.outside.remove(name)
            self.enabled[name] = False
        if name not in self.enabled:
            return None
        self.enabled[name] = enabled
        return key

    def duplicate_profile(self, _method, key):
        return f"{key}:copy"

    def delete_profile(self, _method, key) -> bool:
        return self.enabled.pop(key.removeprefix("key:"), None) is not None


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setattr("settings.dpi.launch_method.get_current_launch_method", lambda default="": "zapret2_mode")
    store = MainWindowStateStore(AppUiState(launch_phase="stopped"))
    control = FakeControl(store)
    runtime = SimpleNamespace(launch_control=control, snapshot=lambda: SimpleNamespace(pid=77))
    core = CliCore(presets=FakePresets(), profile=FakeProfiles(), runtime=runtime, ui_state=store)
    return SimpleNamespace(core=core, control=control, store=store, run=Dispatcher(core).execute)


def _json(world, *args) -> dict:
    code, text = world.run([*args, "--json"])
    answer = json.loads(text)
    assert answer["code"] == code
    return answer


def test_status_tells_the_phase_the_mode_and_the_preset(world) -> None:
    data = _json(world, "status")["data"]
    assert (data["phase"], data["running"], data["mode"], data["preset"]) == ("stopped", False, "zapret2_mode", "Default v1.txt")
    assert data["window_answers"] is True


def test_start_presses_the_switch_and_waits_for_running(world) -> None:
    answer = _json(world, "start")
    assert answer["ok"] and answer["data"]["phases"] == ["starting", "running"]
    assert world.control.calls == ["start"]
    assert _json(world, "start")["data"]["already"] is True
    assert world.control.calls == ["start"], "a running program is not started twice"


def test_a_failed_start_is_a_failure_with_the_reason(world) -> None:
    world.control.script["start"] = ["starting", "failed"]
    world.store.update(launch_last_error="драйвер занят")
    code, text = world.run(["start"])
    assert code == EXIT_FAILED and "драйвер занят" in text


def test_a_start_that_fails_again_is_not_taken_for_the_old_failure(world) -> None:
    world.store.update(launch_phase="failed")
    assert world.run(["start"])[0] == EXIT_OK


def test_a_start_given_while_the_old_mode_is_still_closing_waits_for_the_new_bypass(world) -> None:
    # win10 2026-12-25: «mode set zapret2», then «start» → «не запустился: DPI успешно остановлен», and the bypass came up
    world.store.update(launch_phase="stopping")
    world.control.script["start"] = ["stopped", "starting", "running"]

    slow = world.control._play

    def play(name: str) -> None:
        world.store.update(launch_phase="stopped")
        world.control.script[name] = ["starting", "running"]
        threading.Timer(0.4, slow, args=(name,)).start()

    world.control._play = play
    answer = _json(world, "start")
    assert answer["ok"] and answer["data"]["phases"] == ["stopped", "starting", "running"]


def test_start_answers_when_the_start_itself_is_over(world, monkeypatch) -> None:
    over = threading.Event()
    world.control.settling = lambda: not over.is_set()
    threading.Timer(0.5, over.set).start()
    assert _json(world, "start")["data"]["seconds"] >= 0.4
    monkeypatch.setattr(launch, "SETTLE_S", 0.2)
    world.control.settling = lambda: True
    assert _json(world, "restart")["ok"], "a start that never settles does not hang the command"


def test_a_start_that_ends_stopped_is_still_a_failure(world, monkeypatch) -> None:
    world.control.script["start"] = ["starting", "stopped"]
    assert world.run(["start"])[0] == EXIT_FAILED
    monkeypatch.setattr(launch, "NO_REACTION_S", 0.2)
    world.store.update(launch_phase="stopping")
    world.control.script["start"] = ["stopped"]
    assert world.run(["start"])[0] == EXIT_FAILED, "the old bypass closed and nothing started after it"


def test_restart_does_not_stop_at_the_stopped_phase_in_the_middle(world) -> None:
    world.store.update(launch_phase="running", launch_running=True)
    answer = _json(world, "restart")
    assert answer["ok"] and answer["data"]["phase"] == "running"


def test_a_start_that_hangs_ends_with_its_own_exit_code(world) -> None:
    world.control.script["start"] = ["starting"]
    code, text = world.run(["start", "--timeout", "0.3"])
    assert code == EXIT_TIMEOUT and "starting" in text


def test_a_start_that_nobody_reacts_to_is_reported(world, monkeypatch) -> None:
    monkeypatch.setattr(launch, "NO_REACTION_S", 0.2)
    world.control.script["start"] = []
    code, text = world.run(["start"])
    assert code == EXIT_FAILED and "не вызвала никаких действий" in text


def test_no_wait_returns_at_once(world) -> None:
    world.control.script["start"] = ["starting"]
    assert _json(world, "start", "--no-wait")["data"]["accepted"] is True


def test_exit_from_outside_answers_before_the_program_leaves(world, monkeypatch) -> None:
    monkeypatch.setattr(launch, "EXIT_HEAD_START_S", 0.05)
    left = threading.Event()
    world.control.exit_program = lambda *, stop_dpi: (world.control.calls.append(stop_dpi), left.set())
    assert world.run(["exit", "--stop"])[0] == EXIT_OK
    assert world.control.calls == []
    assert left.wait(2) and world.control.calls == [True]


def test_a_preset_is_selected_by_a_loose_name_without_quotes(world) -> None:
    assert _json(world, "preset", "select", "youtube")["data"]["preset"] == "YouTube.txt"
    assert world.core.presets.selected == "YouTube.txt"


def test_an_exact_name_wins_over_a_longer_one(world) -> None:
    world.core.presets.selected = "YouTube.txt"
    assert _json(world, "preset", "select", "Default", "v1")["data"]["preset"] == "Default v1.txt"


def test_an_unclear_name_is_refused_with_the_candidates(world) -> None:
    answer = _json(world, "preset", "select", "default")
    assert answer["code"] == EXIT_FAILED and answer["data"]["candidates"] == ["Default v1.txt", "Default v1 (game filter).txt"]
    assert world.core.presets.selected == "Default v1.txt"


def test_the_window_names_the_preset_exactly_and_for_its_own_mode(world) -> None:
    data = _json(world, "preset", "select", "--mode", "zapret1", "--file", "Any.txt")["data"]
    assert (data["mode"], data["preset"], data["already"]) == ("zapret1_mode", "Any.txt", False)


def test_presets_are_refused_where_the_mode_has_none(world, monkeypatch) -> None:
    monkeypatch.setattr("settings.dpi.launch_method.get_current_launch_method", lambda default="": "orchestra")
    code, text = world.run(["preset", "list"])
    assert code == EXIT_FAILED and "пресетов нет" in text


def test_a_profile_that_is_not_in_the_preset_is_added_by_on_and_named_by_the_rest(world) -> None:
    # win10 2026-12-25: «profile new» said «создан, включить: profile on», and «profile on» did not find it
    for words in (["profile", "off", "Signal"], ["profile", "show", "Signal"], ["profile", "delete", "signal"]):
        code, text = world.run(words)
        assert code == EXIT_FAILED and "profile on Signal" in text
    assert world.run(["profile", "on", "signal"])[0] == EXIT_OK
    assert _json(world, "profile", "list", "Signal")["data"]["profiles"][0]["enabled"] is True
    assert "не найден" in world.run(["profile", "on", "no such"])[1]


def test_profiles_are_listed_and_switched(world) -> None:
    rows = _json(world, "profile", "list")["data"]["profiles"]
    assert [(row["name"], row["enabled"]) for row in rows] == [("YouTube TCP", True), ("Discord", False)]
    assert world.run(["profile", "on", "discord"])[0] == EXIT_OK
    assert world.core.profile.enabled["Discord"] is True


def test_a_profile_that_is_gone_is_marked_for_the_window(world) -> None:
    answer = _json(world, "profile", "off", "--key", "key:nothing")
    assert answer["code"] == EXIT_FAILED and answer["data"]["not_found"] is True


def test_profile_copy_and_delete(world) -> None:
    assert _json(world, "profile", "copy", "discord")["data"]["key"] == "key:Discord:copy"
    assert world.run(["profile", "delete", "discord"])[0] == EXIT_OK
    assert "Discord" not in world.core.profile.enabled


@pytest.mark.parametrize(
    "words",
    (["nonsense"], ["preset"], ["start", "now"], ["status", "--no-wait"], ["start", "--timeout"], ["start", "--timeout", "nan"], ["preset", "list", "--file", "x"]),
)
def test_wrong_words_are_a_usage_error_and_change_nothing(world, words) -> None:
    code, text = world.run(words)
    assert code == EXIT_USAGE and "help" in text
    assert world.control.calls == []


def test_an_unexpected_error_still_answers(world, monkeypatch) -> None:
    def _boom(_method):
        raise ValueError("диск")

    monkeypatch.setattr(world.core.presets, "list_preset_manifests", _boom)
    answer = _json(world, "preset", "list")
    assert answer["code"] == EXIT_FAILED and "диск" in answer["message"]


def test_json_is_plain_ascii(world) -> None:
    _code, text = world.run(["help", "--json"])
    assert text.isascii()
    names = {row["command"] for row in json.loads(text)["data"]["commands"]}
    assert names == {command.name for command in catalog.COMMANDS if not command.hidden}


def test_every_command_is_in_the_help_and_has_its_own_name(world) -> None:
    names = [command.name for command in catalog.COMMANDS]
    assert len(names) == len(set(names))
    text = world.run([])[1]
    for command in catalog.COMMANDS:
        assert (f"  {command.name} " in text and command.summary in text) is not command.hidden


def test_a_frozen_window_is_named_instead_of_hanging(world, monkeypatch) -> None:
    monkeypatch.setattr("cli.core_port.WINDOW_THREAD_TIMEOUT_S", 0.1)
    world.core.ui_state.set_ui_thread_marshaller(SimpleNamespace(is_ui_thread=lambda: False, post=lambda action: None))
    from cli.model import CommandFailed

    with pytest.raises(CommandFailed, match="не отвечает") as failure:
        world.core.in_window_thread(lambda: None, timeout=0.1)
    assert failure.value.code == EXIT_TIMEOUT and failure.value.data == {"window_frozen": True}


def test_status_is_answered_while_a_start_is_waiting(world) -> None:
    world.control.script["start"] = ["starting"]
    waiting = threading.Thread(target=world.run, args=(["start", "--timeout", "3"],), daemon=True)
    waiting.start()
    data = _json(world, "status")["data"]
    assert data["phase"] in {"stopped", "starting"}
    assert _json(world, "stop")["ok"], "stop must reach the core while start still waits"
    waiting.join(3)
    assert not waiting.is_alive()
