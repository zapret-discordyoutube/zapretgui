"""Окно и замок Python: ждущие потоки спят, а на время сборки страницы окно берёт замок сразу, но недолго.

Замеры win10, 26.12.2026, и причина именно таких чисел — в ui.gui_thread_priority.
"""

from __future__ import annotations

import inspect
import os
import re
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PyQt6.QtWidgets import QApplication  # noqa: E402

from ui import gui_thread_priority  # noqa: E402
from ui.gui_thread_priority import (  # noqa: E402
    BACKGROUND_GIL_SWITCH_INTERVAL_SEC,
    GUI_GIL_SWITCH_INTERVAL_SEC,
    set_gui_gil_priority,
)


_APP = QApplication.instance() or QApplication([])


class GuiGilSwitchIntervalTests(unittest.TestCase):
    def setUp(self) -> None:
        self._original_interval = sys.getswitchinterval()
        self.addCleanup(sys.setswitchinterval, self._original_interval)

    def test_a_waiting_thread_sleeps_and_does_not_spin(self) -> None:
        # Windows turns anything below a millisecond into zero: the waiting threads then spin and take the cores from the one that
        # works. 0.5 ms stood here until 26.12.2026: 22 s stops, a page of 50 ms took 5 s beside one thread that parses JSON.
        self.assertGreaterEqual(GUI_GIL_SWITCH_INTERVAL_SEC, 0.001)
        self.assertLess(GUI_GIL_SWITCH_INTERVAL_SEC, BACKGROUND_GIL_SWITCH_INTERVAL_SEC)

    def test_the_precise_clock_lives_only_with_the_window_on_the_screen(self) -> None:
        asked: list[bool] = []
        desktop = SimpleNamespace(set_precise_clock=asked.append)
        with patch("platforms.current", return_value=SimpleNamespace(desktop=desktop)), patch.object(gui_thread_priority, "_precise", False):
            for shown in (True, True, False, False, True, False):
                set_gui_gil_priority(shown)
        self.assertEqual(asked, [True, False, True, False])  # in pairs: Windows counts them

    def test_startup_lowers_the_interval(self) -> None:
        from main.qt_runtime import apply_gui_gil_switch_interval

        sys.setswitchinterval(0.005)

        apply_gui_gil_switch_interval()

        self.assertEqual(sys.getswitchinterval(), GUI_GIL_SWITCH_INTERVAL_SEC)

    def test_hidden_window_returns_python_default(self) -> None:
        # В трее рывков никто не видит, а ждущий замка поток при коротком
        # интервале не спит, а крутится.
        set_gui_gil_priority(True)
        set_gui_gil_priority(False)

        self.assertEqual(sys.getswitchinterval(), BACKGROUND_GIL_SWITCH_INTERVAL_SEC)
        self.assertEqual(BACKGROUND_GIL_SWITCH_INTERVAL_SEC, 0.005)


class WindowRushTests(unittest.TestCase):
    """A page is built: the window takes the lock at once, but only for a quarter of a second."""

    def setUp(self) -> None:
        self.addCleanup(sys.setswitchinterval, sys.getswitchinterval())
        self.addCleanup(set_gui_gil_priority, False)
        set_gui_gil_priority(True)

    def test_it_is_short_and_nested_builds_are_one(self) -> None:
        rush, usual = gui_thread_priority.RUSH_GIL_SWITCH_INTERVAL_SEC, GUI_GIL_SWITCH_INTERVAL_SEC
        with gui_thread_priority.window_rush():
            self.assertAlmostEqual(sys.getswitchinterval(), rush)
            with gui_thread_priority.window_rush():
                pass
            self.assertAlmostEqual(sys.getswitchinterval(), rush)
        self.assertAlmostEqual(sys.getswitchinterval(), usual)
        self.assertEqual(gui_thread_priority.rush_number(), 0)

    def test_a_long_build_stops_spinning_and_the_next_one_starts_anew(self) -> None:
        with gui_thread_priority.window_rush():
            first = gui_thread_priority.rush_number()
            gui_thread_priority.end_long_rush(first)
            self.assertAlmostEqual(sys.getswitchinterval(), GUI_GIL_SWITCH_INTERVAL_SEC)
        with gui_thread_priority.window_rush():
            gui_thread_priority.end_long_rush(first)  # the guard was late: this is another page
            self.assertAlmostEqual(sys.getswitchinterval(), gui_thread_priority.RUSH_GIL_SWITCH_INTERVAL_SEC)

    def test_the_guard_ends_each_of_several_long_builds(self) -> None:
        from ui import python_lock_crowd

        ended: list[int] = []
        done = threading.Event()

        def end(number: int) -> None:
            ended.append(number)
            gui_thread_priority.end_long_rush(number)

        with patch.object(python_lock_crowd, "RUSH_LIMIT_S", 0.03), patch.object(python_lock_crowd, "end_long_rush", end):
            threading.Thread(target=python_lock_crowd._limit_rushes, daemon=True).start()
            for _build in range(3):
                with gui_thread_priority.window_rush():
                    number, until = gui_thread_priority.rush_number(), 200
                    while number not in ended and until:
                        done.wait(0.01)
                        until -= 1
                    self.assertIn(number, ended)

    def test_a_hidden_window_never_spins(self) -> None:
        set_gui_gil_priority(False)
        with gui_thread_priority.window_rush():
            self.assertAlmostEqual(sys.getswitchinterval(), BACKGROUND_GIL_SWITCH_INTERVAL_SEC)

    def test_every_build_of_a_page_goes_through_it(self) -> None:
        from ui import block_build

        with block_build.gui_build_turn():
            self.assertAlmostEqual(sys.getswitchinterval(), gui_thread_priority.RUSH_GIL_SWITCH_INTERVAL_SEC)


class GilPriorityWiringTests(unittest.TestCase):
    def test_startup_turns_it_on_before_the_window_exists(self) -> None:
        from main import qt_runtime

        # На запуск приходится больше всего фоновой работы.
        self.assertIn("apply_gui_gil_switch_interval()", inspect.getsource(qt_runtime.ensure_qt_runtime))

    def test_window_presence_owns_it_after_startup(self) -> None:
        from main import entry

        source = inspect.getsource(entry._finish_event_loop_bootstrap)

        self.assertIn("install_window_presence(window)", source)

    def test_the_clock_of_windows_is_changed_in_one_place(self) -> None:
        source_root = Path(gui_thread_priority.__file__).resolve().parents[1]
        users = sorted(str(path.relative_to(source_root)).replace("\\", "/") for path in source_root.rglob("*.py") if "timeBeginPeriod" in path.read_text(encoding="utf-8"))
        self.assertEqual(users, ["platforms/windows/desktop.py"])

    def test_nobody_sets_an_interval_that_spins(self) -> None:
        source_root = Path(gui_thread_priority.__file__).resolve().parents[1]
        users = sorted(str(path.relative_to(source_root)).replace("\\", "/") for path in source_root.rglob("*.py") if re.search(r"^[^#\n]*sys\.setswitchinterval\(", path.read_text(encoding="utf-8"), re.M))
        self.assertEqual(users, ["ui/gui_thread_priority.py"])


if __name__ == "__main__":
    unittest.main()
