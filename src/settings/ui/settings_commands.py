"""What the pages press about the mode and the switches of the program: commands (cli.commands.settings)."""

from __future__ import annotations

from types import SimpleNamespace

from cli.bus import payload_of


class DpiSettingsCommands:
    def __init__(self, commands) -> None:
        self._commands = commands

    @staticmethod
    def describe_visibility(method: str):
        from settings.mode import is_orchestra_launch_method

        return SimpleNamespace(show_orchestra_settings=bool(is_orchestra_launch_method(method)))

    @staticmethod
    def get_launch_method() -> str:
        from settings.dpi.launch_method import get_current_launch_method

        return get_current_launch_method()

    def create_dpi_settings_worker(self, request_id: int, *, action: str, method: str = "", parent=None):
        from settings.dpi.workers import DpiSettingsWorker

        run = {
            "load_initial_state": lambda: payload_of(self._commands.run("mode show")),
            "apply_launch_method": lambda: payload_of(self._commands.run("mode set", method)),
        }[action]
        return DpiSettingsWorker(request_id, action=action, run_action=run, parent=parent)


class ProgramSettingsCommands:
    def __init__(self, commands) -> None:
        self._commands = commands

    def _ask(self, name: str, word: str = "", **call):
        return payload_of(self._commands.run(name, word, **call))

    def load_program_settings_snapshot(self):
        return self._ask("settings list")

    def save_program_setting(self, action: str, value: object, *, status_callback=None):
        return self._ask("settings set", attachment={"action": action, "value": value, "status": status_callback})

    def remember_tray_close_mode(self, mode: str) -> bool:
        return payload_of(self._commands.peek("settings remember-close", str(mode or "normal")))

    def publish_program_settings_snapshot(self, snapshot) -> bool:
        return bool(payload_of(self._commands.peek("settings publish", attachment=snapshot)))

    def attach_program_settings_runtime(self, owner, *, apply_snapshot_fn) -> None:
        payload_of(self._commands.peek("settings follow", attachment={"owner": owner, "apply": apply_snapshot_fn}))

    def create_program_settings_save_worker(self, request_id: int, *, action: str, value: object, parent=None):
        from program_settings.workers import ProgramSettingsSaveWorker

        def _save(value: object, *, status_callback=None):
            return self.save_program_setting(action, value, status_callback=status_callback)

        return ProgramSettingsSaveWorker(request_id, action=action, value=value, save_action=_save, parent=parent)

    def create_program_settings_load_worker(self, request_id: int, *, parent=None):
        from program_settings.workers import ProgramSettingsLoadWorker

        return ProgramSettingsLoadWorker(request_id, load_program_settings_snapshot=self.load_program_settings_snapshot, parent=parent)

    def create_program_settings_admin_check_worker(self, request_id: int, *, parent=None):
        from program_settings.workers import ProgramSettingsAdminCheckWorker

        return ProgramSettingsAdminCheckWorker(request_id, is_user_admin=lambda: self._ask("settings admin"), parent=parent)

    def create_sidebar_expanded_save_worker(self, *, expanded: bool, state_key: str, parent=None):
        from program_settings.workers import SidebarExpandedStateSaveWorker

        return SidebarExpandedStateSaveWorker(
            expanded=bool(expanded),
            state_key=state_key,
            save_ui_state_settings=lambda values: self._ask("settings ui-state", attachment=dict(values)),
            parent=parent,
        )


__all__ = ["DpiSettingsCommands", "ProgramSettingsCommands"]
