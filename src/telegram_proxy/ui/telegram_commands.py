"""What the pages of Telegram Proxy press: commands (cli.commands.telegram).

Starting, stopping, saving a setting and the hosts file are commands. The rest (the manager with its counters and signals, the
texts, the checks) still comes straight from the core and stands in window_core_calls.txt.
"""

from __future__ import annotations

from cli.bus import payload_of


class TelegramProxyCommands:
    def __init__(self, commands, core) -> None:
        self._commands = commands
        self._core = core

    def __getattr__(self, name: str):
        return getattr(self._core, name)

    def create_start_worker(self, *, manager=None, parent=None):
        # --step: the page remembers "enabled" itself, together with its other settings
        return self._core.create_start_worker(start=lambda: self._commands.run("telegram start", flags=("--step",)).ok, parent=parent)

    def create_stop_runtime_worker(self, *, manager=None, emit_status: bool = False, parent=None):
        flags = ("--step",) if emit_status else ("--step", "--quiet")
        return self._core.create_stop_runtime_worker(stop=lambda: payload_of(self._commands.run("telegram stop", flags=flags)), parent=parent)

    def request_settings_save(self, action: str, **values) -> None:
        payload_of(self._commands.peek("telegram set", attachment={"action": action, **values}))

    def create_hosts_worker(self, request_id: int, *, action: str, parent=None):
        return self._core.create_hosts_worker(
            request_id, action=action, run_action=lambda word: payload_of(self._commands.run("telegram hosts", word)), parent=parent,
        )


__all__ = ["TelegramProxyCommands"]
