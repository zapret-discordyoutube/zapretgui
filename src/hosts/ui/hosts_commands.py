"""What the pages of the hosts editor press: commands of the program (cli.commands.hosts) in background workers."""

from __future__ import annotations

import json

from cli.bus import payload_of
from hosts.call_worker import HostsCallWorker


class HostsCommands:
    def __init__(self, commands) -> None:
        self._commands = commands

    def _worker(self, request_id: int, name: str, parent, **call):
        return HostsCallWorker(request_id, lambda: payload_of(self._commands.run(name, **call)), name=name, parent=parent)

    def peek_page_snapshot(self):
        return payload_of(self._commands.peek("hosts peek"))

    def create_snapshot_worker(self, request_id: int, parent=None):
        return self._worker(request_id, "hosts list", parent)

    def create_apply_worker(self, request_id: int, changes: dict, adobe: bool | None, clear: bool, parent=None):
        options = {"--changes": json.dumps(dict(changes or {}), ensure_ascii=False)}
        if adobe is not None:
            options["--adobe"] = "on" if adobe else "off"
        return self._worker(request_id, "hosts apply", parent, options=options, flags=("--clear",) if clear else ())

    def create_address_check_worker(self, request_id: int, names, parent=None):
        return self._worker(request_id, "hosts check", parent, options={"--services": json.dumps(list(names or ()), ensure_ascii=False)})

    def create_open_hosts_file_worker(self, request_id: int, parent=None):
        return self._worker(request_id, "hosts open", parent)

    def create_permission_restore_worker(self, request_id: int, parent=None):
        return self._worker(request_id, "hosts unlock", parent)

    def create_file_text_worker(self, request_id: int, parent=None):
        return self._worker(request_id, "hosts file", parent)

    def create_file_save_worker(self, request_id: int, text: str, parent=None):
        return self._worker(request_id, "hosts write", parent, attachment=str(text or ""))


__all__ = ["HostsCommands"]
