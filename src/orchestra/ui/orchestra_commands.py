"""What the pages of the orchestrator press and read: commands of the program (cli.commands.orchestra)."""

from __future__ import annotations

from cli.bus import payload_of
from cli.commands.orchestra import BY_METHOD


class _Service:
    """Stands where the pages had orchestra.control.OrchestraService; the same names, each one is a command."""

    def __init__(self, commands, core) -> None:
        self._commands = commands
        self._core = core

    def __getattr__(self, name: str):
        command = BY_METHOD.get(name)
        if command is None:
            return getattr(self._core.service(), name)  # counters of the page, folders of the journals

        def _call(*args):
            outcome = self._commands.dispatcher.dispatch(command.split(), from_window=True, attachment=args)
            return payload_of(outcome)

        return _call


class OrchestraCommands:
    def __init__(self, commands, core) -> None:
        self._service = _Service(commands, core)
        self._core = core

    def service(self) -> _Service:
        return self._service

    def __getattr__(self, name: str):
        return getattr(self._core, name)


__all__ = ["OrchestraCommands"]
