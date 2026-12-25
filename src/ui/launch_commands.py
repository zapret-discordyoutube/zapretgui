"""The start / stop buttons of the window: the page, the title and the tray press here, and this gives a command.

The switch itself is in the core (winws_runtime.launch_control); the window reads its state and never presses it directly.
"""

from __future__ import annotations

from PyQt6.QtCore import QObject, pyqtSignal

from winws_runtime.launch_control import toggle_action_for_phase


class LaunchCommands(QObject):
    preparingChanged = pyqtSignal(bool, str)

    def __init__(self, *, commands, launch_control, set_status=None, parent=None) -> None:
        super().__init__(parent)
        self._commands = commands
        self._control = launch_control
        self._set_status = set_status
        self._given = ""  # a start or a restart on its way to the core: a second press must not repeat it
        launch_control.preparingChanged.connect(self.preparingChanged)

    def phase(self) -> str:
        return self._control.phase()

    def is_preparing(self) -> bool:
        return self._control.is_preparing()

    def preparing_text(self) -> str:
        return self._control.preparing_text()

    def toggle(self) -> str:
        """Gives start or stop by the current phase and returns which one ("" when there is nothing to do)."""
        if self._given or self.is_preparing():
            return ""
        action = toggle_action_for_phase(self.phase())
        if action == "start":
            self.start()
        elif action == "stop":
            self.stop()
        return action

    def start(self) -> None:
        self._give("start")

    def restart(self) -> None:
        self._give("restart")

    def stop(self) -> None:
        # never held back: "stop" is also how a start is cancelled
        self._commands.submit("stop", flags=("--no-wait",), on_done=self._show_failure)

    def stop_and_exit(self) -> None:
        self._commands.submit("exit", flags=("--stop",), on_done=self._show_failure)

    def _give(self, name: str) -> None:
        if self._given or self.is_preparing():
            return
        self._given = name
        self._commands.submit(name, flags=("--no-wait",), on_done=self._on_given)

    def _on_given(self, outcome) -> None:
        self._given = ""
        self._show_failure(outcome)

    def _show_failure(self, outcome) -> None:
        if not outcome.ok and callable(self._set_status):
            self._set_status(outcome.text)


__all__ = ["LaunchCommands"]
