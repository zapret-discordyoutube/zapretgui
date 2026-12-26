"""Single-instance: the Windows backend (mutex + event) and how the shell start uses it."""

from __future__ import annotations

from platforms.stub import make_platform

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

PROJECT_SRC = Path(__file__).resolve().parents[1] / "src"
if str(PROJECT_SRC) not in sys.path:
    sys.path.insert(0, str(PROJECT_SRC))

import platforms.windows.single_instance as win_single
from platforms.base import InstanceLock, Platform
from platforms.windows.single_instance import WindowsSingleInstance


class MutexTests(unittest.TestCase):
    def _acquire(self, *answers, session=1):
        """answers: (handle, error) of the name for the whole computer and of the old name for one session."""
        kernel32 = Mock()
        errors = []

        def create(_attributes, _owner, _name):
            handle, error = answers[len(errors)]
            errors.append(error)
            return handle

        kernel32.CreateMutexW.side_effect = create
        with patch.object(win_single, "_kernel32", return_value=kernel32), patch.object(
            win_single, "_last_error", lambda: errors[-1]
        ), patch.object(win_single, "_session_id", return_value=session):
            lock = WindowsSingleInstance().acquire("Name")
        return lock, kernel32

    def test_the_lock_is_one_for_the_whole_computer(self) -> None:
        lock, kernel32 = self._acquire((7, 0), (8, 0))
        self.assertFalse(lock.already_running)
        self.assertEqual([call.args[2] for call in kernel32.CreateMutexW.call_args_list], ["Global\\Name", "Name"])

    def test_a_copy_in_another_windows_session_is_seen(self) -> None:
        # ZAP-07CE 2026-12-26: two copies ran and closed each other's engine three times in ten minutes
        lock, _ = self._acquire((7, win_single.ERROR_ALREADY_EXISTS), (8, 0))
        self.assertTrue(lock.already_running)

    def test_a_copy_of_another_user_refuses_the_mutex_and_is_seen(self) -> None:
        lock, _ = self._acquire((0, win_single.ERROR_ACCESS_DENIED), (8, 0))
        self.assertTrue(lock.already_running)

    def test_an_older_version_knows_only_the_name_of_its_session(self) -> None:
        lock, _ = self._acquire((7, 0), (8, win_single.ERROR_ALREADY_EXISTS))
        self.assertTrue(lock.already_running)

    def test_in_the_session_of_services_both_names_are_one_object(self) -> None:
        # win10 2026-12-26: the second name found our own mutex, the program would never open there
        lock, kernel32 = self._acquire((7, 0), (8, win_single.ERROR_ALREADY_EXISTS), session=0)
        self.assertFalse(lock.already_running)
        self.assertEqual(kernel32.CreateMutexW.call_count, 1)

    def test_release_closes_both_handles_once(self) -> None:
        lock, kernel32 = self._acquire((7, 0), (8, 0))
        lock.release()
        lock.release()
        self.assertEqual(sorted(call.args[0] for call in kernel32.CloseHandle.call_args_list), [7, 8])
        self.assertEqual(kernel32.ReleaseMutex.call_count, 2)

    def test_a_mutex_windows_could_not_make_means_not_running(self) -> None:
        out_of_memory = 8
        lock, kernel32 = self._acquire((0, out_of_memory), (0, out_of_memory))
        lock.release()  # nothing to release, must not raise
        self.assertFalse(lock.already_running)
        kernel32.ReleaseMutex.assert_not_called()


class ShowEventTests(unittest.TestCase):
    def test_create_show_signal_stores_handle_and_is_idempotent(self) -> None:
        kernel32 = Mock()
        kernel32.CreateEventW.return_value = 42
        instance = WindowsSingleInstance()

        with patch.object(win_single, "_kernel32", return_value=kernel32):
            self.assertTrue(instance.create_show_signal())
            self.assertTrue(instance.create_show_signal())

        kernel32.CreateEventW.assert_called_once_with(None, False, False, win_single.SHOW_EVENT_NAME)
        self.assertEqual(instance._show_event_handle, 42)

    def test_create_show_signal_returns_false_on_failure(self) -> None:
        kernel32 = Mock()
        kernel32.CreateEventW.return_value = 0
        instance = WindowsSingleInstance()

        with patch.object(win_single, "_kernel32", return_value=kernel32):
            self.assertFalse(instance.create_show_signal())

        self.assertIsNone(instance._show_event_handle)

    def test_signal_returns_false_when_event_missing(self) -> None:
        kernel32 = Mock()
        kernel32.OpenEventW.return_value = 0

        with patch.object(win_single, "_kernel32", return_value=kernel32):
            self.assertFalse(WindowsSingleInstance().signal_running_instance())

        kernel32.SetEvent.assert_not_called()

    def test_signal_sets_and_closes_handle(self) -> None:
        kernel32 = Mock()
        kernel32.OpenEventW.return_value = 5
        kernel32.SetEvent.return_value = 1

        with patch.object(win_single, "_kernel32", return_value=kernel32):
            self.assertTrue(WindowsSingleInstance().signal_running_instance())

        kernel32.OpenEventW.assert_called_once_with(
            win_single.EVENT_MODIFY_STATE, False, win_single.SHOW_EVENT_NAME
        )
        kernel32.SetEvent.assert_called_once_with(5)
        kernel32.CloseHandle.assert_called_once_with(5)

    def test_signal_closes_handle_even_when_set_fails(self) -> None:
        kernel32 = Mock()
        kernel32.OpenEventW.return_value = 5
        kernel32.SetEvent.return_value = 0

        with patch.object(win_single, "_kernel32", return_value=kernel32):
            self.assertFalse(WindowsSingleInstance().signal_running_instance())

        kernel32.CloseHandle.assert_called_once_with(5)


class ShowEventWatcherTests(unittest.TestCase):
    def test_watcher_invokes_callback_per_signal_and_stops_on_failure(self) -> None:
        results = iter([win_single.WAIT_OBJECT_0, win_single.WAIT_OBJECT_0, 0xFFFFFFFF])  # last: WAIT_FAILED
        received: list[str] = []

        thread = WindowsSingleInstance().start_show_watcher(
            lambda: received.append("show"),
            wait_fn=lambda: next(results),
        )
        self.assertIsNotNone(thread)
        thread.join(timeout=5)

        self.assertFalse(thread.is_alive())
        self.assertEqual(received, ["show", "show"])

    def test_watcher_stops_on_abandoned_wait(self) -> None:
        WAIT_ABANDONED = 0x80
        thread = WindowsSingleInstance().start_show_watcher(
            lambda: self.fail("callback must not be called"),
            wait_fn=lambda: WAIT_ABANDONED,
        )
        thread.join(timeout=5)
        self.assertFalse(thread.is_alive())

    def test_watcher_requires_created_event(self) -> None:
        self.assertIsNone(WindowsSingleInstance().start_show_watcher(lambda: None))


def _fake_platform(*, already_running: bool, signal_delivered: bool = True):
    """A platform whose single-instance answers are scripted; returns it with its parts."""
    messages = MagicMock()
    privileges = MagicMock(gui_needs_elevation=True)
    privileges.is_elevated.return_value = True
    single = MagicMock()
    release = Mock()
    single.acquire.return_value = InstanceLock(already_running=already_running, _release=release)
    single.signal_running_instance.return_value = signal_delivered
    platform = make_platform(name="fake", messages=messages, privileges=privileges, single_instance=single,
                        services=MagicMock(), launch=MagicMock())
    return platform, messages, single, release


class ShellSecondInstanceTests(unittest.TestCase):
    """The already-running branch of shell_bootstrap: a message box appears only for a
    manual start whose signal was not delivered."""

    def _run_bootstrap(self, argv: list[str], *, signal_delivered: bool):
        from main import shell

        platform, messages, _single, _release = _fake_platform(
            already_running=True, signal_delivered=signal_delivered
        )
        with patch.object(shell, "current_platform", return_value=platform):
            with self.assertRaises(SystemExit) as ctx:
                shell.shell_bootstrap(argv)

        self.assertEqual(ctx.exception.code, 0)
        return messages.show

    def test_no_messagebox_when_signal_delivered(self) -> None:
        self._run_bootstrap(["zapret.exe"], signal_delivered=True).assert_not_called()

    def test_no_messagebox_for_tray_launch_even_without_signal(self) -> None:
        self._run_bootstrap(["zapret.exe", "--tray"], signal_delivered=False).assert_not_called()

    def test_messagebox_for_manual_launch_without_signal(self) -> None:
        self._run_bootstrap(["zapret.exe"], signal_delivered=False).assert_called_once()

    def test_first_instance_creates_show_signal_right_after_the_lock(self) -> None:
        from main import shell

        platform, _messages, single, release = _fake_platform(already_running=False)
        calls: list[str] = []
        single.acquire.side_effect = lambda name: calls.append("lock") or InstanceLock(
            already_running=False, _release=release
        )
        single.create_show_signal.side_effect = lambda: calls.append("signal") or True

        with (
            patch.object(shell, "current_platform", return_value=platform),
            patch.object(shell, "register_exit_step") as register_exit_step,
        ):
            start_in_tray = shell.shell_bootstrap(["zapret.exe", "--tray"])
            # The lock is freed by an exit step: otherwise after os._exit at the end
            # the program would still count as running.
            register_exit_step.assert_called_once()
            register_exit_step.call_args.args[1]()

        release.assert_called_once_with()
        self.assertTrue(start_in_tray)
        self.assertEqual(calls, ["lock", "signal"])


if __name__ == "__main__":
    unittest.main()
