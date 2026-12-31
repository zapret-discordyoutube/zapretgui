"""Post-mortem diagnosis acceptance tests (.agent/tasks/postmortem-diagnosis/spec.md).

AC1: diagnose_unexpected_winws_exit builds cause-specific messages.
AC2: LaunchRuntimeService uses the injected diagnoser on the 3rd missed probe,
     falls back to the generic message, stays backward compatible without it.
AC3: runner post-mortem accessors.
AC4: resolve_unexpected_exit_message logs exactly one ERROR with data,
     stays silent without a runner/snapshot.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import sys
import tempfile
import unittest
from unittest.mock import patch


PROJECT_SRC = Path(__file__).resolve().parents[1] / "src"
if str(PROJECT_SRC) not in sys.path:
    sys.path.insert(0, str(PROJECT_SRC))


class DiagnoseUnexpectedExitTests(unittest.TestCase):
    def test_silent_exit_for_code_one_without_output(self) -> None:
        """Причина такого отказа не угадывается, а устанавливается пробами."""
        from winws_runtime.health.post_mortem import diagnose_unexpected_winws_exit
        from winws_runtime.health.silent_exit_probe import SilentExitReport

        with patch(
            "winws_runtime.health.post_mortem.probe_silent_exit",
            return_value=SilentExitReport(verified=("файлы программы на месте",)),
        ):
            result = diagnose_unexpected_winws_exit(1, "", exe_name="winws2.exe")

        self.assertEqual(result.kind, "silent_exit")
        self.assertIn("winws2.exe", result.message)
        self.assertIn("не выдав ни одного сообщения", result.message)
        self.assertIn("Причина не установлена", result.message)

    def test_crash_codes_are_reported_as_crash(self) -> None:
        from winws_runtime.health.post_mortem import diagnose_unexpected_winws_exit

        for code in (0xC0000005, 0xC0000409):
            result = diagnose_unexpected_winws_exit(code, "", exe_name="winws2.exe")
            self.assertEqual(result.kind, "crash", hex(code))
            self.assertIn("аварийное завершение", result.message)
            self.assertIn(f"0x{code:08X}", result.message)

    def test_windivert_output_uses_start_time_diagnosis(self) -> None:
        from winws_runtime.health.post_mortem import diagnose_unexpected_winws_exit

        with patch(
            "winws_runtime.health.process_health_check.diagnose_winws_exit",
            return_value=SimpleNamespace(
                cause="Драйвер WinDivert выгружен",
                solution="Перезапустите Zapret",
            ),
        ):
            result = diagnose_unexpected_winws_exit(
                34,
                "windivert: error opening filter: The service cannot be started",
                exe_name="winws2.exe",
            )

        self.assertEqual(result.kind, "diagnosed")
        self.assertIn("winws2.exe неожиданно завершился", result.message)
        self.assertIn("Драйвер WinDivert выгружен", result.message)
        self.assertIn("Перезапустите Zapret", result.message)

    _NORMAL_START = (
        "github version v1.0.9-136-g6f1382e-native-40\n"
        "we have 43 user defined desync profile(s) and default low priority profile 0\n"
        "we have 0 user defined desync template(s)\n"
        "Loading hostlist C:/Zapret/Dev/lists/other.txt\n"
        "Loaded 4 hosts from C:/Zapret/Dev/windivert.filter/x.txt\n"
    )

    def test_engine_closed_by_another_program_is_not_a_windivert_error(self) -> None:
        """Отчёты 2026-12-22: «Ошибка WinDivert (код 1). we have 0 user defined desync template(s)»."""
        from winws_runtime.health.post_mortem import diagnose_unexpected_winws_exit

        for code in (1, -1, 0xFFFFFFFF):
            result = diagnose_unexpected_winws_exit(code, self._NORMAL_START, exe_name="winws2.exe")
            self.assertEqual(result.kind, "closed_from_outside", code)
            self.assertNotIn("WinDivert", result.message)
            self.assertNotIn("desync template", result.message)

    def test_normal_work_of_the_engine_is_not_the_reason_of_the_exit(self) -> None:
        """Отчёты 27–29.12.2026: «(код 15): loaded in 15 ms, 0 packets passed…», «(код 1): (nonfatal) cannot apply dupsid…»."""
        from winws_runtime.engine.process_control import ENGINE_KILL_EXIT_CODE
        from winws_runtime.health.post_mortem import diagnose_unexpected_winws_exit

        work = "loaded in 15 ms, 0 packets passed untouched meanwhile\n(nonfatal) cannot apply dupsid tls mod. payload is not valid tls.\n"
        for code in (1, 15, ENGINE_KILL_EXIT_CODE):
            result = diagnose_unexpected_winws_exit(code, self._NORMAL_START + work, exe_name="winws2.exe")
            self.assertEqual(result.kind, "closed_from_outside", code)
            self.assertNotIn("loaded in", result.message)
            self.assertNotIn("nonfatal", result.message)
        self.assertIn("другая копия Zapret", result.message)

    def test_an_error_of_one_strategy_is_not_the_reason_of_the_exit(self) -> None:
        """Отчёты 22.0.1.88: «завершился (код 1): desync ERROR. passing packet unmodified.»"""
        from winws_runtime.health.post_mortem import diagnose_unexpected_winws_exit

        packet = ("LUA ERROR: C:/Zapret/Dev/lua/zapret-antidpi.lua:102: invalid dissect data\n"
                  "LUA ERROR in send:strategy=multisplit_17 | in ipv4 tcp, headers 64, data 0\n"
                  "desync ERROR. passing packet unmodified.\n")
        result = diagnose_unexpected_winws_exit(1, self._NORMAL_START + packet, exe_name="winws2.exe")
        self.assertEqual(result.kind, "closed_from_outside")
        self.assertNotIn("desync", result.message)

    def test_a_stop_command_from_outside_is_named(self) -> None:
        """Отчёты 22.0.1.86, .95: «неожиданно завершился (код 0): TERM received !» — и ни слова, кто его остановил."""
        from winws_runtime.health.post_mortem import diagnose_unexpected_winws_exit

        with patch("winws_runtime.runtime.process_probe.other_zapret_programs", return_value=[r"d:\old\zapret.exe"]):
            result = diagnose_unexpected_winws_exit(0, self._NORMAL_START + "TERM received !\n", exe_name="winws2.exe")
        self.assertEqual(result.kind, "closed_from_outside")
        self.assertIn("вторая копия Zapret", result.message)
        self.assertIn(r"d:\old\zapret.exe", result.message)
        asked = "stop asked by Windows: console event 5 (the user signs out)\nTERM received !\n"
        result = diagnose_unexpected_winws_exit(0, self._NORMAL_START + asked, exe_name="winws2.exe")
        self.assertIn("the user signs out", result.message)
        self.assertNotIn("копия", result.message)

    def test_the_crash_record_of_the_engine_goes_to_the_log_only(self) -> None:
        from winws_runtime.health import post_mortem

        lines = []
        record = "CRASH 0xc0000005 at 00000211fe0e16a0 (no module)\nCRASH registers: ax 1\n"
        with patch.object(post_mortem, "log", lambda text, level="INFO": lines.append(text)):
            result = post_mortem.diagnose_unexpected_winws_exit(0xC0000005, record, exe_name="winws2.exe")
        self.assertEqual(result.kind, "crash")
        self.assertNotIn("registers", result.message)
        self.assertEqual(len([x for x in lines if "CRASH" in x]), 2)

    def test_a_crash_without_a_record_says_so_in_the_log(self) -> None:
        from winws_runtime.health import post_mortem

        lines = []
        with patch.object(post_mortem, "log", lambda text, level="INFO": lines.append(text)):
            post_mortem.diagnose_unexpected_winws_exit(0xC0000005, self._NORMAL_START, exe_name="winws2.exe")
        self.assertEqual(len([x for x in lines if "записи о падении движок не оставил" in x]), 1)

    def test_a_script_that_does_not_load_stays_the_reason(self) -> None:
        from winws_runtime.health.winws_output import relevant_error_line

        self.assertIn("LUA ERROR", relevant_error_line(self._NORMAL_START + "LUA ERROR: my.lua:3: oops\n"))

    def test_engine_closed_right_after_the_start(self) -> None:
        from winws_runtime.health.post_mortem import closed_at_start_message

        self.assertIn("закрыла другая программа", closed_at_start_message(0xFFFFFFFF, self._NORMAL_START))
        self.assertEqual("", closed_at_start_message(1, self._NORMAL_START))
        self.assertEqual("", closed_at_start_message(-1, self._NORMAL_START + "could not read 'x.txt'\n"))

    def test_windows_shutdown_is_named(self) -> None:
        from winws_runtime.health.post_mortem import diagnose_unexpected_winws_exit

        result = diagnose_unexpected_winws_exit(0x40010004, self._NORMAL_START, exe_name="winws2.exe")
        self.assertEqual(result.kind, "session_end")
        self.assertIn("выключение компьютера", result.message)
        # отчёты 26.12.2026: обычные строки движка превращали выключение компьютера в сбой
        for line in ("(nonfatal) cannot apply dupsid tls mod. payload is not valid tls.\n", "load: 14 s, 4 Mbit/s, send errors 0\n"):
            result = diagnose_unexpected_winws_exit(0x40010004, self._NORMAL_START + line, exe_name="winws2.exe")
            self.assertEqual(result.kind, "session_end", line)

    def test_a_stack_overflow_tells_how_much_memory_was_left(self) -> None:
        """22.0.1.152, ZAP-FAB9: recursion or no memory? The journal could not say."""
        from unittest.mock import patch

        from winws_runtime.health import post_mortem

        lines: list[str] = []
        with patch.object(post_mortem, "log", side_effect=lambda text, _level="INFO": lines.append(text)), \
             patch("platforms.windows.machine_facts.memory_left", return_value="свободно 7 из 8 МБ"):
            post_mortem.diagnose_unexpected_winws_exit(0xC00000FD - 2**32, "", exe_name="winws2.exe")
            post_mortem.log_memory_after_stack_overflow(0xC0000005)
        self.assertEqual(1, sum("свободно 7 из 8 МБ" in line for line in lines))

    def test_a_stack_overflow_of_the_engine_is_a_crash(self) -> None:
        from winws_runtime.health.post_mortem import diagnose_unexpected_winws_exit

        result = diagnose_unexpected_winws_exit(0xC00000FD, self._NORMAL_START + "stop asked by a program: command term\n", exe_name="winws2.exe")
        self.assertEqual(result.kind, "crash")
        self.assertIn("0xC00000FD", result.message)

    def test_real_windivert_error_with_code_one_keeps_its_reason(self) -> None:
        from winws_runtime.health.post_mortem import diagnose_unexpected_winws_exit

        result = diagnose_unexpected_winws_exit(
            1, self._NORMAL_START + "windivert: recv failed. errno 5\n", exe_name="winws2.exe")
        self.assertEqual(result.kind, "diagnosed")
        self.assertIn("recv failed", result.message)

    def test_transient_dll_init_kind_is_classified(self) -> None:
        from winws_runtime.health.post_mortem import diagnose_unexpected_winws_exit

        result = diagnose_unexpected_winws_exit(0xC0000142, "", exe_name="winws2.exe")
        self.assertEqual(result.kind, "transient_dll_init")
        self.assertIn("инициализировать DLL", result.message)

    def test_generic_fallback_contains_code_and_relevant_line(self) -> None:
        from winws_runtime.health.post_mortem import diagnose_unexpected_winws_exit

        result = diagnose_unexpected_winws_exit(
            7,
            "line one\nsome error happened here\n",
            exe_name="winws.exe",
        )
        self.assertEqual(result.kind, "unknown")
        self.assertIn("(код 7)", result.message)
        self.assertIn("some error happened here", result.message)
        self.assertIn("winws.exe", result.message)


class LaunchRuntimeServiceDiagnoserTests(unittest.TestCase):
    def _make_service(self, diagnoser):
        from app.state_store import AppUiState, MainWindowStateStore
        from winws_runtime.state import LaunchRuntimeService

        store = MainWindowStateStore(AppUiState())
        if diagnoser is None:
            service = LaunchRuntimeService(store)
        else:
            service = LaunchRuntimeService(store, unexpected_exit_diagnoser=diagnoser)
        service.begin_start(launch_method="zapret2_mode", expected_process="winws2.exe")
        service.mark_running(pid=4242, expected_process="winws2.exe")
        return service

    def _drive_process_loss(self, service) -> None:
        with patch(
            "winws_runtime.state.launch_runtime_service.is_winws_process_pid_alive",
            return_value=False,
        ):
            for _probe in range(3):
                service.observe_process_details({})

    def test_third_missed_probe_uses_diagnoser_message(self) -> None:
        service = self._make_service(lambda: "winws2.exe неожиданно завершился: тест")

        self._drive_process_loss(service)

        snapshot = service.snapshot()
        self.assertEqual(snapshot.phase, "failed")
        self.assertEqual(snapshot.last_error, "winws2.exe неожиданно завершился: тест")

    def test_empty_diagnoser_result_falls_back_to_generic_message(self) -> None:
        service = self._make_service(lambda: "")

        self._drive_process_loss(service)

        snapshot = service.snapshot()
        self.assertEqual(snapshot.phase, "failed")
        self.assertEqual(snapshot.last_error, "winws2.exe не найден среди активных процессов")

    def test_raising_diagnoser_falls_back_to_generic_message(self) -> None:
        def _boom() -> str:
            raise RuntimeError("diagnosis exploded")

        service = self._make_service(_boom)

        self._drive_process_loss(service)

        snapshot = service.snapshot()
        self.assertEqual(snapshot.phase, "failed")
        self.assertEqual(snapshot.last_error, "winws2.exe не найден среди активных процессов")

    def test_service_without_diagnoser_keeps_previous_behavior(self) -> None:
        service = self._make_service(None)

        self._drive_process_loss(service)

        snapshot = service.snapshot()
        self.assertEqual(snapshot.phase, "failed")
        self.assertEqual(snapshot.last_error, "winws2.exe не найден среди активных процессов")

    def test_diagnoser_not_called_before_third_miss(self) -> None:
        calls: list[int] = []

        def _diagnoser() -> str:
            calls.append(1)
            return "причина"

        service = self._make_service(_diagnoser)
        with patch(
            "winws_runtime.state.launch_runtime_service.is_winws_process_pid_alive",
            return_value=False,
        ):
            service.observe_process_details({})
            service.observe_process_details({})

        self.assertEqual(calls, [])
        self.assertEqual(service.snapshot().phase, "running")


class RunnerPostMortemAccessorTests(unittest.TestCase):
    def test_zapret2_reads_remembered_startup_output_file(self) -> None:
        from winws_runtime.runners.zapret2_runner import Winws2StrategyRunner

        runner = object.__new__(Winws2StrategyRunner)
        with tempfile.TemporaryDirectory() as tmp:
            output_path = Path(tmp) / "winws2_startup_x.log"
            output_path.write_text("boot ok\nwindivert: driver gone\n", encoding="utf-8")
            runner._last_startup_output_path = str(output_path)

            self.assertIn("windivert: driver gone", runner.read_post_mortem_output())

        runner._last_startup_output_path = ""
        self.assertEqual(runner.read_post_mortem_output(), "")

    def test_the_end_of_a_long_output_is_read_too(self) -> None:
        # report of 22.0.1.98: the engine died after half an hour, its CRASH lines stood behind the first 64 KB
        from winws_runtime.runners.zapret2_runner import Winws2StrategyRunner

        runner = object.__new__(Winws2StrategyRunner)
        with tempfile.TemporaryDirectory() as tmp:
            output_path = Path(tmp) / "winws2_startup_x.log"
            output_path.write_text("github version v1\n" + "some line of a long session\n" * 20000 + "CRASH 0xc0000005 at 1\n", encoding="utf-8")
            runner._last_startup_output_path = str(output_path)
            output = runner.read_post_mortem_output()
        self.assertTrue(output.startswith("github version v1"))
        self.assertTrue(output.endswith("CRASH 0xc0000005 at 1"))
        self.assertLess(len(output), 140_000)
        self.assertEqual({line for line in output.splitlines()[1:-1]}, {"some line of a long session"})

    def test_zapret1_has_no_post_mortem_output(self) -> None:
        from winws_runtime.runners.zapret1_runner import Winws1StrategyRunner

        runner = object.__new__(Winws1StrategyRunner)
        self.assertEqual(runner.read_post_mortem_output(), "")

    def test_snapshot_none_for_absent_or_alive_process(self) -> None:
        from winws_runtime.runners.zapret1_runner import Winws1StrategyRunner

        runner = object.__new__(Winws1StrategyRunner)
        runner.running_process = None
        self.assertIsNone(runner.build_post_mortem_snapshot())

        runner.running_process = SimpleNamespace(poll=lambda: None)
        runner.current_launch_label = "Preset"
        self.assertIsNone(runner.build_post_mortem_snapshot())

    def test_snapshot_for_dead_process_contains_exit_facts(self) -> None:
        from winws_runtime.runners.zapret2_runner import Winws2StrategyRunner

        runner = object.__new__(Winws2StrategyRunner)
        runner.running_process = SimpleNamespace(poll=lambda: 1)
        runner.current_launch_label = "Default v1"
        runner._last_startup_output_path = ""

        snapshot = runner.build_post_mortem_snapshot()

        self.assertEqual(snapshot["exit_code"], 1)
        self.assertEqual(snapshot["strategy_name"], "Default v1")
        self.assertEqual(snapshot["output"], "")


class ResolveUnexpectedExitMessageTests(unittest.TestCase):
    class _LogRecorder:
        def __init__(self) -> None:
            self.records: list[tuple[str, str]] = []

        def __call__(self, message, level="INFO", *args, **kwargs) -> None:
            self.records.append((str(message), str(level)))

        def error_messages(self) -> list[str]:
            return [message for message, level in self.records if level == "ERROR"]

    def test_returns_message_and_logs_single_error_for_dead_process(self) -> None:
        from winws_runtime.health.post_mortem import resolve_unexpected_exit_message

        runner = SimpleNamespace(
            winws_exe=r"G:\zapret\exe\winws2.exe",
            build_post_mortem_snapshot=lambda: {
                "exit_code": 1,
                "output": "",
                "strategy_name": "Default v1",
            },
        )
        recorder = self._LogRecorder()
        from winws_runtime.health.silent_exit_probe import SilentExitReport

        with (
            patch("winws_runtime.runners.runner_factory.get_current_runner", return_value=runner),
            patch("winws_runtime.health.post_mortem.log", recorder),
            patch(
                "winws_runtime.health.post_mortem.probe_silent_exit",
                return_value=SilentExitReport(verified=("файлы программы на месте",)),
            ) as probe,
        ):
            message = resolve_unexpected_exit_message()

        self.assertIn("winws2.exe", message)
        self.assertIn("не выдав ни одного сообщения", message)
        self.assertEqual(probe.call_args.kwargs["exe_path"], r"G:\zapret\exe\winws2.exe")
        self.assertEqual(recorder.error_messages(), [message])

    def test_returns_empty_and_silent_without_runner(self) -> None:
        from winws_runtime.health.post_mortem import resolve_unexpected_exit_message

        recorder = self._LogRecorder()
        with (
            patch("winws_runtime.runners.runner_factory.get_current_runner", return_value=None),
            patch("winws_runtime.health.post_mortem.log", recorder),
        ):
            message = resolve_unexpected_exit_message()

        self.assertEqual(message, "")
        self.assertEqual(recorder.error_messages(), [])

    def test_returns_empty_and_silent_for_alive_process(self) -> None:
        from winws_runtime.health.post_mortem import resolve_unexpected_exit_message

        runner = SimpleNamespace(
            winws_exe="winws2.exe",
            build_post_mortem_snapshot=lambda: None,
        )
        recorder = self._LogRecorder()
        with (
            patch("winws_runtime.runners.runner_factory.get_current_runner", return_value=runner),
            patch("winws_runtime.health.post_mortem.log", recorder),
        ):
            message = resolve_unexpected_exit_message()

        self.assertEqual(message, "")
        self.assertEqual(recorder.error_messages(), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
