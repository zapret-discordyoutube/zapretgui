"""Small sections of the window whose buttons are commands (cli.commands.service).

An adapter stands where the page had the core. What it does not name yet still comes straight from the core and is counted in
window_core_calls.txt.
"""

from __future__ import annotations

from cli.bus import payload_of


class _Adapter:
    def __init__(self, commands, core) -> None:
        self._commands = commands
        self._core = core

    def __getattr__(self, name: str):
        return getattr(self._core, name)

    def _switch(self, name: str, word: str, value: bool) -> None:
        payload_of(self._commands.peek(name, f"{word} {'on' if value else 'off'}".strip()))


class LogsCommands(_Adapter):
    def set_reports_enabled(self, value: bool) -> None:
        self._switch("reports auto", "", value)

    def send_log_to_developers(self, on_done) -> None:
        """``on_done(result, code)`` comes to the window thread."""

        def _answer(outcome) -> None:
            on_done(str(outcome.data.get("result") or "later"), str(outcome.data.get("code") or ""))

        self._commands.submit("reports send", on_done=_answer)


class UpdaterCommands(_Adapter):
    def _set(self, name: str, enabled: bool) -> None:
        outcome = self._commands.dispatcher.dispatch(["update", "set", name, "on" if enabled else "off"], from_window=True)
        payload_of(outcome)

    def set_auto_update_enabled(self, enabled: bool) -> None:
        self._set("auto", enabled)

    def set_share_updates_lan(self, enabled: bool) -> None:
        self._set("share-lan", enabled)

    def set_share_updates_internet(self, enabled: bool) -> None:
        self._set("share-internet", enabled)

    def set_update_skipped_version(self, version: str) -> None:
        payload_of(self._commands.run("update skip", str(version or "")))

    def clear_sharing_activity(self) -> None:
        payload_of(self._commands.peek("update clear-sharing"))


class PremiumCommands(_Adapter):
    def start_pairing(self):
        return payload_of(self._commands.run("premium pair"))

    def test_connection(self):
        return payload_of(self._commands.run("premium test"))

    def request_status_refresh(self, *, force: bool = False) -> None:
        payload_of(self._commands.dispatcher.dispatch(["premium", "refresh", *(() if force else ("--soft",))], from_window=True))

    def create_reset_storage_worker(self, request_id: int, *, parent=None):
        return self._core.create_reset_storage_worker(
            request_id, reset_storage=lambda: payload_of(self._commands.run("premium reset")), parent=parent,
        )


class BlockcheckCommands(_Adapter):
    def create_blockcheck_worker(self, **request):
        def _run(worker) -> None:
            outcome = self._commands.run("check run", attachment=worker)
            if outcome.data.get("busy"):
                worker.finished.emit({"failed": True, "error": outcome.text})  # an agent's check is running

        return self._core.create_blockcheck_worker(run_by_command=_run, **request)

    def create_strategy_scan_worker(self, **request):
        def _run(worker) -> None:
            outcome = self._commands.run("check find", attachment=worker)
            if outcome.data.get("busy"):  # an agent's check is running
                worker.refuse(outcome.text)

        return self._core.create_strategy_scan_worker(run_by_command=_run, **request)

    def create_strategy_apply_worker(self, request_id: int, **request):
        return self._core.create_strategy_apply_worker(
            request_id, apply_strategy=lambda **row: payload_of(self._commands.run("check apply", attachment=row)), **request
        )

    def create_user_domain_action_worker(self, request_id: int, **request):
        return self._core.create_user_domain_action_worker(
            request_id,
            run_user_domain_action=lambda action, domain: payload_of(self._commands.run("check sites", attachment=(action, domain))),
            **request,
        )

    def write_working_address(self, host: str, ip: str, closed: str = "") -> bool:
        """«Записать в hosts» in the outcome of the search. Called in the background."""
        return self._commands.run("hosts spare", host, options={"--address": ip, "--closed": closed}).ok


class FakesCommands:
    def __init__(self, commands) -> None:
        self._commands = commands

    def _worker(self, request_id: int, what: str, name: str, parent, word: str = "", **options):
        from fakes.workers import FakesTaskWorker

        return FakesTaskWorker(request_id, task=lambda: payload_of(self._commands.run(name, word, options=options)), task_name=what, parent=parent)

    def create_snapshot_worker(self, request_id: int, *, parent=None):
        return self._worker(request_id, "чтение фейков", "fakes list", parent)

    def create_import_worker(self, request_id: int, *, source_path: str, name: str, description: str = "", parent=None):
        return self._worker(request_id, "добавление фейка", "fakes add", parent, name, **{"--from": source_path, "--about": description})

    def create_delete_worker(self, request_id: int, *, name: str, parent=None):
        return self._worker(request_id, "удаление фейка", "fakes delete", parent, **{"--name": name})

    def open_user_fakes_folder(self) -> None:
        payload_of(self._commands.run("fakes open"))


__all__ = ["BlockcheckCommands", "FakesCommands", "LogsCommands", "PremiumCommands", "UpdaterCommands"]
