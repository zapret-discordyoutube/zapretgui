"""Small sections of the window whose buttons are commands (cli.commands.service).

An adapter stands where the page had the core: an action is a command, the rest is reading and is written down in ui.core_reads.
"""

from __future__ import annotations

from types import FunctionType, MethodType

from cli.bus import payload_of
from ui.core_reads import refuse_inside


class CommandAdapter:
    section = ""  # the names of ui.core_reads

    def __init__(self, commands, core) -> None:
        self._bus = commands  # not «_commands»: the features have a method of that name, and it must stay reachable
        self._core = core

    def __getattr__(self, name: str):
        if name.startswith("create_"):
            # the core builds the worker over this object, so the action inside it is the command named here
            factory = vars(type(self._core)).get(name)
            if isinstance(factory, FunctionType):
                return MethodType(factory, self)
        refuse_inside(self.section, name)
        return getattr(self._core, name)

    def _run(self, name: str, word: str = "", **request):
        return payload_of(self._bus.run(name, word, **request))

    def _switch(self, name: str, word: str, value: bool) -> None:
        payload_of(self._bus.peek(name, f"{word} {'on' if value else 'off'}".strip()))


class RuntimeCommands(CommandAdapter):
    """The state of the bypass. Its buttons are in ui.launch_commands."""

    section = "runtime"

    def create_preset_runtime_coordinator(self, **kwargs):
        return self._core.create_preset_runtime_coordinator(**kwargs)  # built by the core over itself: it switches presets, not the window


class HostsReads(CommandAdapter):
    """Which sites open only through hosts. The pages of the hosts editor have hosts.ui.hosts_commands."""

    section = "hosts"


class LogsCommands(CommandAdapter):
    section = "logs"

    def open_logs_folder(self):
        return self._run("open", "logs")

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
    section = "updater"

    def open_update_channel(self, _channel: str = ""):
        return self._run("open", "update-channel")

    def note_auto_install_attempt(self, version: str):
        return self._run("update note-attempt", str(version or ""))

    def remember_whats_new(self, version: str, history):
        return self._run("update remember-news", str(version or ""), attachment=history)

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

    def load_release_history(self, version: str):
        return self._run("update news", str(version or ""))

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
    section = "premium"

    def open_extend_bot(self):
        return self._run("open", "premium-bot")

    def create_open_guide_worker(self, request_id: int, *, parent=None):
        from app.external_workers import ExternalOpenUrlWorker

        return ExternalOpenUrlWorker(request_id, url="premium-guide", open_url=lambda name: self._run("open", name), parent=parent)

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
    section = "blockcheck"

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

    def create_apply_check_worker(self, host: str, **request):
        """After «Применить»: the site through the preset of the person."""
        return self._core.create_apply_check_worker(
            host, run_by_command=lambda worker: self._bus.run("check verify", host, attachment=worker), **request,
        )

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


class AppearanceCommands(CommandAdapter):
    section = "appearance"

    def save(self, action: str, value=None):
        return self._run("look set", attachment=(action, value))

    def load(self):
        return self._run("look list")


class ExternalCommands(CommandAdapter):
    section = "external_actions"

    def open_url(self, url: str):
        return self._run("open url", str(url or ""))

    def open_place(self, name: str):
        return self._run("open", name)


class NoticeCommands:
    """The buttons of the notifications. Each one is called in the background worker of the notification center."""

    def __init__(self, commands) -> None:
        self._bus = commands

    def _fix(self, name: str, word: str = "", **call):
        return payload_of(self._bus.run(f"fix {name}", word, **call))

    def disable_proxy(self):
        return self._fix("proxy")

    def disable_warning(self, product: str) -> bool:
        return bool(self._fix("no-warning", product))

    def execute_windivert_autofix(self, action: str):
        return self._fix("driver", attachment=action)

    def install_windows_server_wlanapi(self):
        return self._fix("wlanapi")

    def close_foreign_winws(self, pids: str):
        return self._fix("foreign-winws", pids)

    def run_browser_fix(self, value: str):
        return self._fix("browser", value)

    def keep_hosts_lines(self, signature: str):
        return self._fix("hosts-lines", flags=("--keep",), attachment=signature)

    def unblock_hosts(self, names):
        return self._fix("hosts-lines", ",".join(names))

    def install_package_update(self, version: str):
        return payload_of(self._bus.run("update package", version))

    def prepare_launch_conflict_resolution(self, request_id: int, *, close_conflicts: bool):
        return self._fix("conflict", "close" if close_conflicts else "ignore", attachment=request_id)

    # the next three come from the window thread and only hand over: the start itself has threads of its own
    def _press(self, name: str, word: str = "", **call):
        return payload_of(self._bus.peek(f"fix {name}", word, **call))

    def continue_start_after_conflict_resolution(self, request_id: int):
        return self._press("conflict", "continue", attachment=request_id)

    def cancel_start_after_conflict_prompt(self, request_id: int):
        return self._press("conflict", "cancel", attachment=request_id)

    def start_dpi(self):
        return self._press("start-again")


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


__all__ = [
    "AppearanceCommands", "BlockcheckCommands", "CommandAdapter", "ExternalCommands", "FakesCommands", "HostsReads", "LogsCommands",
    "NoticeCommands", "PremiumCommands", "RuntimeCommands", "UpdateServiceCommands", "UpdaterCommands",
]
