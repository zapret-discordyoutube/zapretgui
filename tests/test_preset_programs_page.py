"""Страница «Программы»: показывает правило пресета, сохраняет выбор через поток, кнопку не выключает."""
from __future__ import annotations

from pathlib import Path
import sys
import time
import unittest
from unittest.mock import MagicMock

PROJECT_SRC = Path(__file__).resolve().parents[1] / "src"
if str(PROJECT_SRC) not in sys.path:
    sys.path.insert(0, str(PROJECT_SRC))

from PyQt6.QtWidgets import QApplication  # noqa: E402

from profile.program_lists import PRESET_RULE_ONLY, PRESET_RULE_SKIP, PresetProgramRule  # noqa: E402
from profile.program_rule_worker import PresetProgramRuleWorker  # noqa: E402


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _wait(predicate, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)


class PresetProgramsPageTests(unittest.TestCase):
    def setUp(self) -> None:
        _app()
        from profile.ui.preset_programs_page import Zapret2PresetProgramsPage

        self.saved: list[tuple[str, tuple[str, ...]]] = []
        self.rule = PresetProgramRule(PRESET_RULE_SKIP, ("qbittorrent.exe",))

        def load_worker(request_id, _launch_method, parent=None):
            return PresetProgramRuleWorker(request_id, lambda: self.rule, parent)

        def save_worker(request_id, _launch_method, *, mode, programs, parent=None):
            def _save():
                self.saved.append((mode, tuple(programs)))
                self.rule = PresetProgramRule(mode, tuple(programs))
                return self.rule

            return PresetProgramRuleWorker(request_id, _save, parent)

        self.page = Zapret2PresetProgramsPage(
            create_preset_program_rule_load_worker=load_worker,
            create_preset_program_rule_save_worker=save_worker,
            open_profiles=MagicMock(),
            open_root=MagicMock(),
        )
        self.addCleanup(self.page.deleteLater)

    def test_shows_the_rule_of_the_preset(self) -> None:
        self.page.on_page_activated()
        _wait(lambda: self.page._loaded_rule is not None)
        self.assertTrue(self.page._mode_buttons[PRESET_RULE_SKIP].isChecked())
        self.assertEqual(self.page._programs_edit.toPlainText(), "qbittorrent.exe")
        self.assertIn("обход не трогает", self.page._status.text())

    def test_save_sends_mode_and_programs_and_keeps_the_button_enabled(self) -> None:
        self.page._mode_buttons[PRESET_RULE_ONLY].setChecked(True)
        self.page._programs_edit.setPlainText("steam.exe, C:\\Games\\tankix.exe\nsteam.exe")
        self.page._on_save_clicked()
        self.assertTrue(self.page._save_button.isEnabled())
        _wait(lambda: bool(self.saved) and not self.page._saving)
        self.assertEqual(self.saved, [(PRESET_RULE_ONLY, ("steam.exe", "tankix.exe"))])

    def test_a_late_load_does_not_overwrite_what_the_person_is_typing(self) -> None:
        self.page._mode_buttons[PRESET_RULE_ONLY].setChecked(True)
        self.page._programs_edit.setPlainText("steam.exe")
        self.page.on_page_activated()
        _wait(lambda: self.page._loaded_rule is not None)
        self.assertTrue(self.page._mode_buttons[PRESET_RULE_ONLY].isChecked())
        self.assertEqual(self.page._programs_edit.toPlainText(), "steam.exe")
        self.assertIn("ещё не сохранены", self.page._status.text())

    def test_empty_list_is_not_saved_for_only_and_skip(self) -> None:
        self.page._mode_buttons[PRESET_RULE_ONLY].setChecked(True)
        self.page._programs_edit.setPlainText("  ")
        self.page._on_save_clicked()
        self.assertEqual(self.saved, [])
        self.assertIn("хотя бы одну программу", self.page._status.text())

    def test_breadcrumbs_lead_back(self) -> None:
        self.page._on_breadcrumb_item_changed("profiles")
        self.page._open_profiles.assert_called_once()
        self.page._on_breadcrumb_item_changed("control")
        self.page._open_root.assert_called_once()


if __name__ == "__main__":
    unittest.main()
