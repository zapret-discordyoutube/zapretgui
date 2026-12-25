"""The window gives commands: a button and zapret-cli end in the same place."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from cli.bus import CommandBus
from cli.model import CommandOutcome


class RecordingDispatcher:
    def __init__(self, answer: CommandOutcome | None = None) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.answer = answer or CommandOutcome(name="x", code=0, text="ok")
        self.core = SimpleNamespace(ui_state=SimpleNamespace(post_to_ui_thread=lambda action: action()))

    def dispatch(self, args, *, from_window=False, attachment=None):
        assert from_window
        self.calls.append(tuple(args))
        return self.answer


def _bus(answer=None, *, spawn=lambda job: job()):
    dispatcher = RecordingDispatcher(answer)
    return CommandBus(dispatcher, spawn=spawn), dispatcher


@pytest.fixture
def control():
    from PyQt6.QtCore import QObject, pyqtSignal

    class Control(QObject):
        preparingChanged = pyqtSignal(bool, str)
        now = "stopped"
        preparing = False

        def phase(self):
            return self.now

        def is_preparing(self):
            return self.preparing

        def preparing_text(self):
            return "готовлю"

    return Control()


def _buttons(control, bus, **kwargs):
    from ui.launch_commands import LaunchCommands

    return LaunchCommands(commands=bus, launch_control=control, **kwargs)


def test_the_switch_gives_start_or_stop_by_the_phase(control) -> None:
    bus, dispatcher = _bus()
    buttons = _buttons(control, bus)
    assert buttons.toggle() == "start"
    control.now = "running"
    assert buttons.toggle() == "stop"
    control.now = "stopping"
    assert buttons.toggle() == ""
    buttons.restart()
    buttons.stop_and_exit()
    assert dispatcher.calls == [("start", "--no-wait"), ("stop", "--no-wait"), ("restart", "--no-wait"), ("exit", "--stop")]


def test_a_second_press_does_not_repeat_a_start_but_stop_always_goes(control) -> None:
    jobs = []
    bus, dispatcher = _bus(spawn=jobs.append)
    buttons = _buttons(control, bus)
    buttons.start()
    buttons.start()
    assert buttons.toggle() == ""
    buttons.stop()
    assert len(jobs) == 2
    for job in jobs:
        job()
    assert dispatcher.calls == [("start", "--no-wait"), ("stop", "--no-wait")]
    buttons.start()
    assert len(jobs) == 3, "after the answer the button works again"


def test_a_refused_command_is_shown_and_the_preparing_state_comes_through(control) -> None:
    shown, states = [], []
    bus, _ = _bus(CommandOutcome(name="start", code=1, text="не вышло"))
    buttons = _buttons(control, bus, set_status=shown.append)
    buttons.preparingChanged.connect(lambda active, text: states.append((active, text)))
    buttons.start()
    control.preparingChanged.emit(True, "ждём")
    assert shown == ["не вышло"] and states == [(True, "ждём")]


def test_choosing_a_preset_on_the_page_is_the_command_preset_select() -> None:
    from ui.command_workers import preset_activate_worker_factory

    bus, dispatcher = _bus(CommandOutcome(name="preset select", code=0, text="", data={"preset": "Мой · пресет.txt", "already": False}))
    worker = preset_activate_worker_factory(bus)(
        1, launch_method="zapret2_mode", file_name="Мой · пресет.txt", display_name="Мой", activate_error_level="error", activate_error_mode="friendly",
    )
    result = worker._activate_preset(file_name="Мой · пресет.txt", display_name="Мой")
    assert dispatcher.calls == [("preset", "select", "--mode", "zapret2_mode", "--file", "Мой · пресет.txt")]
    assert result.ok and result.activated_file_name == "Мой · пресет.txt"


@pytest.mark.parametrize(("mode", "shown"), (("friendly", "Не удалось активировать пресет 'A'"), ("raw", "Ошибка: диск")))
def test_a_failed_choice_reaches_the_page_with_the_original_reason(mode, shown) -> None:
    from ui.command_workers import preset_activate_worker_factory

    bus, _ = _bus(CommandOutcome(name="preset select", code=1, text="Ошибка программы: диск", error=OSError("диск")))
    worker = preset_activate_worker_factory(bus)(
        1, launch_method="zapret2_mode", file_name="A.txt", display_name="A", activate_error_level="error", activate_error_mode=mode,
    )
    result = worker._activate_preset(file_name="A.txt", display_name="A")
    assert not result.ok and result.infobar_content == shown and result.log_message == "Ошибка активации пресета: диск"


def test_the_profile_switch_and_menu_are_commands() -> None:
    from ui.command_workers import profile_context_action_worker_factory, profile_enabled_save_worker_factory

    bus, dispatcher = _bus(CommandOutcome(name="profile on", code=0, text="", data={"key": "new", "deleted": True}))
    loaded, saved = [], []
    worker = profile_enabled_save_worker_factory(bus, load_profile_setup=lambda *args: loaded.append(args))(
        1, "zapret2_mode", profile_key="template:x", enabled=True, filter_kind="hostlist", filter_value="a.txt",
    )
    worker.saved.connect(lambda *args: saved.append(args[1:3]))
    worker.run()
    assert loaded == [("zapret2_mode", "new")] and saved == [("new", True)]

    create = profile_context_action_worker_factory(bus, list_profiles=lambda _method: SimpleNamespace(items=()))
    for action in ("duplicate", "delete"):
        create(1, "zapret2_mode", action=action, profile_key="k").run()
    create(1, "zapret2_mode", action="set_enabled", profile_key="k", enabled=False).run()
    assert dispatcher.calls == [
        ("profile", "on", "--mode", "zapret2_mode", "--key", "template:x", "--filter-kind", "hostlist", "--filter-value", "a.txt"),
        ("profile", "copy", "--mode", "zapret2_mode", "--key", "k"),
        ("profile", "delete", "--mode", "zapret2_mode", "--key", "k"),
        ("profile", "off", "--mode", "zapret2_mode", "--key", "k"),
    ]


def test_the_words_of_the_window_are_real_commands() -> None:
    """Every command a button gives exists and takes these switches."""
    from cli.catalog import COMMANDS, find

    given = {
        "start": {"--no-wait"}, "stop": {"--no-wait"}, "restart": {"--no-wait"}, "exit": {"--stop"},
        "preset select": {"--mode", "--file"}, "profile on": {"--mode", "--key", "--filter-kind", "--filter-value"},
        "profile off": {"--mode", "--key"}, "profile copy": {"--mode", "--key"}, "profile delete": {"--mode", "--key"},
    }
    assert COMMANDS
    for name, switches in given.items():
        command, rest = find(name.split())
        assert command is not None and command.name == name and not rest
        assert switches <= {*command.flags, *command.options}
