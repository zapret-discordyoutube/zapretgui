"""Small sections of the window whose buttons are commands (cli.commands.service).

An adapter stands where the page had the core. What it does not name yet still comes straight from the core and is counted in
window_core_calls.txt.
"""

from __future__ import annotations

from types import FunctionType, MethodType

from cli.bus import payload_of


class CommandAdapter:
    def __init__(self, commands, core) -> None:
        self._bus = commands  # not «_commands»: the features have a method of that name, and it must stay reachable
        self._core = core

    def __getattr__(self, name: str):
        if name.startswith("create_"):
            # the core builds the worker over this object, so the action inside it is the command named here
            factory = vars(type(self._core)).get(name)
            if isinstance(factory, FunctionType):
                return MethodType(factory, self)
        return getattr(self._core, name)

    def _run(self, name: str, word: str = "", **request):
        return payload_of(self._bus.run(name, word, **request))

    def _switch(self, name: str, word: str, value: bool) -> None:
        payload_of(self._bus.peek(name, f"{word} {'on' if value else 'off'}".strip()))


class LogsCommands(CommandAdapter):
    def set_reports_enabled(self, value: bool) -> None:
        self._switch("reports auto", "", value)

    def send_log_to_developers(self, on_done) -> None:
        """``on_done(result, code)`` comes to the window thread."""

        def _answer(outcome) -> None:
            on_done(str(outcome.data.get("result") or "later"), str(outcome.data.get("code") or ""))

        self._bus.submit("reports send", on_done=_answer)

    def prepare_support_bundle(self, **request):
        return self._run("support prepare", attachment=("logs", request))


class UpdaterCommands(CommandAdapter):
    def _set(self, name: str, enabled: bool) -> None:
        outcome = self._bus.dispatcher.dispatch(["update", "set", name, "on" if enabled else "off"], from_window=True)
        payload_of(outcome)

    def set_auto_update_enabled(self, enabled: bool) -> None:
        self._set("auto", enabled)

    def set_share_updates_lan(self, enabled: bool) -> None:
        self._set("share-lan", enabled)

    def set_share_updates_internet(self, enabled: bool) -> None:
        self._set("share-internet", enabled)

    def set_update_skipped_version(self, version: str) -> None:
        payload_of(self._bus.run("update skip", str(version or "")))

    def clear_sharing_activity(self) -> None:
        payload_of(self._bus.peek("update clear-sharing"))


class UpdateServiceCommands:
    """The service behind the button «Проверить обновления» or «Обновить»: its start is a command, the rest is read."""

    def __init__(self, commands, service, name: str) -> None:
        self._bus = commands
        self._service = service
        self._name = name

    def __getattr__(self, name: str):
        return getattr(self._service, name)

    def start(self, *args, **kwargs) -> bool:
        words = [*self._name.split(), *(str(arg) for arg in args if arg)]
        return self._bus.dispatcher.dispatch(words, from_window=True, attachment=lambda: self._service.start(*args, **kwargs)).ok


class PremiumCommands(CommandAdapter):
    def start_pairing(self):
        return payload_of(self._bus.run("premium pair"))

    def test_connection(self):
        return payload_of(self._bus.run("premium test"))

    def request_status_refresh(self, *, force: bool = False) -> None:
        payload_of(self._bus.dispatcher.dispatch(["premium", "refresh", *(() if force else ("--soft",))], from_window=True))

    def create_reset_storage_worker(self, request_id: int, *, parent=None):
        return self._core.create_reset_storage_worker(
            request_id, reset_storage=lambda: payload_of(self._bus.run("premium reset")), parent=parent,
        )


class BlockcheckCommands(CommandAdapter):
    def create_blockcheck_worker(self, **request):
        def _run(worker) -> None:
            outcome = self._bus.run("check run", attachment=worker)
            if outcome.data.get("busy"):
                worker.finished.emit({"failed": True, "error": outcome.text})  # an agent's check is running

        return self._core.create_blockcheck_worker(run_by_command=_run, **request)

    def create_strategy_scan_worker(self, **request):
        def _run(worker) -> None:
            outcome = self._bus.run("check find", attachment=worker)
            if outcome.data.get("busy"):  # an agent's check is running
                worker.refuse(outcome.text)

        return self._core.create_strategy_scan_worker(run_by_command=_run, **request)

    def apply_strategy(self, **row):
        return self._run("check apply", attachment=row)

    def run_user_domain_action(self, action: str, domain: str):
        return self._run("check sites", attachment=(action, domain))

    def switch_engine(self, turn_on: bool) -> bool:
        """Zapret on or off for a check. Called in the window thread; True: the switch took the command."""
        return self._bus.dispatcher.dispatch(["check", "engine", "on" if turn_on else "off"], from_window=True).ok

    def prepare_support(self, **request):
        return self._run("support prepare", attachment=("check", request))

    def prepare_strategy_scan_support(self, **request):
        return self._run("support prepare", attachment=("find", request))

    def write_working_address(self, host: str, ip: str, closed: str = "") -> bool:
        """«Записать в hosts» in the outcome of the search. Called in the background."""
        return self._bus.run("hosts spare", host, options={"--address": ip, "--closed": closed}).ok


class FakesCommands:
    def __init__(self, commands) -> None:
        self._bus = commands

    def _worker(self, request_id: int, what: str, name: str, parent, word: str = "", **options):
        from fakes.workers import FakesTaskWorker

        return FakesTaskWorker(request_id, task=lambda: payload_of(self._bus.run(name, word, options=options)), task_name=what, parent=parent)

    def create_snapshot_worker(self, request_id: int, *, parent=None):
        return self._worker(request_id, "чтение фейков", "fakes list", parent)

    def create_import_worker(self, request_id: int, *, source_path: str, name: str, description: str = "", parent=None):
        return self._worker(request_id, "добавление фейка", "fakes add", parent, name, **{"--from": source_path, "--about": description})

    def create_delete_worker(self, request_id: int, *, name: str, parent=None):
        return self._worker(request_id, "удаление фейка", "fakes delete", parent, **{"--name": name})

    def open_user_fakes_folder(self) -> None:
        payload_of(self._bus.run("fakes open"))


__all__ = ["BlockcheckCommands", "CommandAdapter", "FakesCommands", "LogsCommands", "PremiumCommands", "UpdateServiceCommands", "UpdaterCommands"]
