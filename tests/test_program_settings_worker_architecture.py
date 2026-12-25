from __future__ import annotations

import inspect
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.feature_facades.program_settings import ProgramSettingsFeature
import program_settings.workers as program_settings_workers


class ProgramSettingsWorkerArchitectureTests(unittest.TestCase):
    def test_defender_and_max_do_not_use_system_status_load_worker(self) -> None:
        feature_source = inspect.getsource(ProgramSettingsFeature)

        self.assertFalse(hasattr(program_settings_workers, "ProgramSettingsSystemStatusLoadWorker"))
        self.assertNotIn("refresh_program_settings_system_status", feature_source)
        self.assertNotIn("create_program_settings_system_status_load_worker", feature_source)

    def test_auto_dpi_save_action_accepts_worker_status_callback(self) -> None:
        from unittest.mock import patch

        from program_settings.commands import set_auto_dpi_enabled

        with patch("settings.store.set_dpi_autostart") as save_autostart:
            result = set_auto_dpi_enabled(False, status_callback=lambda _message: None)

        save_autostart.assert_called_once_with(False)
        self.assertFalse(result.enabled)
        self.assertIn("отключ", result.message)

    def test_feature_does_not_expose_direct_program_setting_setters(self) -> None:
        for method_name in (
            "set_auto_dpi_enabled",
            "set_tray_close_mode",
            "set_defender_disabled",
            "set_max_block_enabled",
        ):
            self.assertFalse(hasattr(ProgramSettingsFeature, method_name), method_name)

    def test_gui_autostart_migration_runs_through_program_settings_feature(self) -> None:
        commands = SimpleNamespace(
            ensure_gui_autostart_migrated=Mock(return_value=True),
        )
        with patch.object(ProgramSettingsFeature, "_commands", staticmethod(lambda: commands)):
            feature = ProgramSettingsFeature()

            self.assertTrue(feature.ensure_gui_autostart_migrated())

        commands.ensure_gui_autostart_migrated.assert_called_once_with()

    def test_gui_autostart_migration_command_delegates_to_autostart_feature(self) -> None:
        from program_settings.commands import ensure_gui_autostart_migrated

        with patch("autostart.public.ensure_gui_autostart_migrated", return_value=True) as migrate:
            self.assertTrue(ensure_gui_autostart_migrated())

        migrate.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
