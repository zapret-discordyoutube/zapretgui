import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock


class Winws1LaunchDryRunRetryTests(unittest.TestCase):
    def _runner(self, root: Path):
        from winws_runtime.runners.zapret1_runner import Winws1StrategyRunner

        exe = root / "exe" / "winws.exe"
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_text("", encoding="utf-8")

        runner = object.__new__(Winws1StrategyRunner)
        runner.winws_exe = str(exe)
        runner.work_dir = str(root)
        runner.lists_dir = str(root / "lists")
        runner.bin_dir = str(root / "bin")
        runner._state_lock = threading.RLock()
        runner._prepared_preset_cache = {}
        runner.running_process = None
        runner._preset_file_path = ""
        runner.last_error = None
        runner._last_spawn_exit_code = None
        runner._last_spawn_stderr = ""
        runner._set_last_error = Mock()
        runner._set_runner_state_locked = Mock()
        runner._prepare_cleanup_before_spawn_locked = Mock()
        runner._ensure_windivert_ready_before_spawn = Mock(return_value=True)
        return runner

    def test_start_does_not_spawn_when_dry_run_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            preset_path = root / "selected.txt"
            config_path = root / "tmp" / "winws1_at_config" / "selected.txt"
            config_path.parent.mkdir(parents=True)
            preset_path.write_text("--wf-tcp=443", encoding="utf-8")
            config_path.write_text("--wf-tcp=443\n", encoding="utf-8")

            runner = self._runner(root)
            runner._compile_preset_artifact = Mock(
                return_value=SimpleNamespace(
                    validation_ok=True,
                    validation_report="",
                    preset_path=str(preset_path),
                    launch_args=(f"@{config_path}",),
                )
            )
            runner._run_preset_dry_run_locked = Mock(return_value=False)
            runner._spawn_process_locked = Mock(return_value=True)

            ok = runner._start_from_preset_file_locked(
                str(preset_path),
                "Selected",
                retry_count=0,
                max_retries=2,
            )

            self.assertFalse(ok)
            runner._run_preset_dry_run_locked.assert_called_once()
            runner._spawn_process_locked.assert_not_called()

    def test_dry_run_failure_names_where_winws_stopped_and_reports_the_tail(self) -> None:
        # auto reports 2026-12-21: ~40 installs saw «Loading hostlist …» (the first line) as the reason
        import subprocess
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            config_path = root / "selected.txt"
            config_path.write_text("--wf-tcp=443\n", encoding="utf-8")
            runner = self._runner(root)
            runner._get_missing_windows_system_dependencies = Mock(return_value=[])
            runner._winws1_at_config_dir = Mock(return_value=str(root / "at"))
            runner._create_startup_info = Mock(return_value=None)
            out = b"Loading hostlist C:\\Zapret\\Dev\\lists\\russia-blacklist.txt\nloading plain text list\nhostlist stopped here\n"
            done = subprocess.CompletedProcess(args=[], returncode=1, stdout=out, stderr=b"")
            with patch("subprocess.run", return_value=done), patch("reports.public.request_log_upload") as upload:
                ok = runner._run_preset_dry_run_locked(SimpleNamespace(launch_args=(f"@{config_path}",)))
            self.assertFalse(ok)
            message = runner._set_last_error.call_args[0][0]
            self.assertIn("hostlist stopped here", message)
            trigger, summary = upload.call_args[0]
            self.assertEqual(trigger, "engine")
            self.assertEqual(summary["exit_code"], 1)
            self.assertEqual(summary["tail"][-1], "hostlist stopped here")

    def test_not_enough_memory_line_is_the_reason(self) -> None:
        from winws_runtime.health.winws_output import relevant_error_line

        out = "Loading hostlist C:\\l\\big.txt\nloading plain text list\nNot enough memory to store host list : C:\\l\\big.txt\n"
        self.assertTrue(relevant_error_line(out).startswith("Not enough memory"))

    def test_start_retries_code_one_without_stderr_after_successful_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            preset_path = root / "selected.txt"
            config_path = root / "tmp" / "winws1_at_config" / "selected.txt"
            config_path.parent.mkdir(parents=True)
            preset_path.write_text("--wf-tcp=443", encoding="utf-8")
            config_path.write_text("--wf-tcp=443\n", encoding="utf-8")

            runner = self._runner(root)
            runner._compile_preset_artifact = Mock(
                return_value=SimpleNamespace(
                    validation_ok=True,
                    validation_report="",
                    preset_path=str(preset_path),
                    launch_args=(f"@{config_path}",),
                )
            )
            runner._run_preset_dry_run_locked = Mock(return_value=True)

            def spawn_then_success(*_args, **_kwargs):
                if runner._spawn_process_locked.call_count == 1:
                    runner._last_spawn_exit_code = 1
                    runner._last_spawn_stderr = ""
                    return False
                return True

            runner._spawn_process_locked = Mock(side_effect=spawn_then_success)

            ok = runner._start_from_preset_file_locked(
                str(preset_path),
                "Selected",
                retry_count=0,
                max_retries=2,
            )

            self.assertTrue(ok)
            self.assertEqual(runner._spawn_process_locked.call_count, 2)
            runner._prepare_cleanup_before_spawn_locked.assert_any_call(retry_count=0)
            runner._prepare_cleanup_before_spawn_locked.assert_any_call(retry_count=1)


    def test_engine_moved_by_an_update_is_stopped_before_zapret1_starts(self) -> None:
        # auto reports 2026-12-21: after a file update the old winws.exe kept running from .update and held the
        # filter mutex, so the new start failed with «A copy of winws is already running with the same filter»
        from unittest.mock import patch

        from winws_runtime.engine.process_control import EngineStopResult

        own = {"winws.exe": "c:\\zapret\\exe\\winws.exe", "winws2.exe": "c:\\zapret\\exe\\winws2.exe"}
        moved = "c:\\zapret\\.update\\22.0.1.54\\winws.exe"
        with tempfile.TemporaryDirectory() as tmp_dir:
            runner = self._runner(Path(tmp_dir))
            with patch("winws_runtime.runtime.process_probe.get_expected_winws_paths", return_value=own), \
                    patch("winws_runtime.runtime.process_probe.moved_engine_paths", return_value=[moved]), \
                    patch("winws_runtime.runtime.system_ops.stop_engine_processes",
                          return_value=EngineStopResult()) as stop:
                self.assertTrue(runner._stop_own_engine_processes())

        stopped = [str(path) for path in stop.call_args.args[0]]
        self.assertIn(moved, stopped)
        self.assertIn(own["winws.exe"], stopped)

if __name__ == "__main__":
    unittest.main()
