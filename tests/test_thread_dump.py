"""Снимки стеков для разбора зависаний: формат и сторожевой таймер без GIL."""

from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

from log.thread_dump import (
    DISABLE_ENV_VAR,
    FaulthandlerHangTimer,
    format_thread_dump,
    is_thread_dump_disabled,
    save_thread_dump,
)


def _current_frame():
    import inspect

    return inspect.currentframe()


class ThreadDumpFormatTests(unittest.TestCase):
    def test_lists_threads_and_marks_gui_thread(self) -> None:
        gui_ident = threading.get_ident()

        report = format_thread_dump(stalled_seconds=7.5, gui_thread_ident=gui_ident)

        self.assertIn("UI FREEZE REPORT", report)
        self.assertIn("7.5с", report)
        self.assertIn(f"Thread {gui_ident}", report)
        self.assertIn("[GUI]", report)
        # Стек текущего потока обязан быть в отчёте: иначе дамп бесполезен.
        self.assertIn("test_lists_threads_and_marks_gui_thread", report)

    def test_includes_background_thread_stack(self) -> None:
        started = threading.Event()
        release = threading.Event()

        def _worker() -> None:
            started.set()
            release.wait(5.0)

        worker = threading.Thread(target=_worker, name="DumpProbeThread", daemon=True)
        worker.start()
        self.addCleanup(worker.join, 5.0)
        self.addCleanup(release.set)
        started.wait(5.0)

        report = format_thread_dump(stalled_seconds=9.0, gui_thread_ident=None)

        # Виновник блокировки интерфейса обычно в чужом потоке — он и нужен.
        self.assertIn("DumpProbeThread", report)
        self.assertIn("_worker", report)

    def test_survives_thread_without_name_entry(self) -> None:
        report = format_thread_dump(
            stalled_seconds=6.0,
            gui_thread_ident=None,
            frames={999_999: _current_frame()},
            threads=[],
        )

        self.assertIn("Thread 999999: <unknown>", report)
        self.assertIn("GUI thread id: неизвестен", report)


class SaveThreadDumpTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tempdir.cleanup)
        self.folder = Path(self._tempdir.name)

    def test_writes_report_into_folder(self) -> None:
        path = save_thread_dump("отчёт", folder=self.folder / "nested")

        self.assertTrue(path)
        self.assertEqual(Path(path).read_text(encoding="utf-8"), "отчёт")
        self.assertTrue(Path(path).name.startswith("freeze_"))

    def test_unwritable_target_returns_empty_string(self) -> None:
        blocked = self.folder / "not-a-dir"
        blocked.write_text("busy", encoding="utf-8")

        # Диагностика не имеет права падать: неудачная запись — просто пустой путь.
        self.assertEqual(save_thread_dump("отчёт", folder=blocked), "")


class DisableFlagTests(unittest.TestCase):
    def test_flag_reading(self) -> None:
        self.assertTrue(is_thread_dump_disabled({DISABLE_ENV_VAR: "1"}))
        self.assertFalse(is_thread_dump_disabled({DISABLE_ENV_VAR: "0"}))
        self.assertFalse(is_thread_dump_disabled({}))

    def test_reads_process_environment_by_default(self) -> None:
        previous = os.environ.get(DISABLE_ENV_VAR)
        os.environ[DISABLE_ENV_VAR] = "1"
        try:
            self.assertTrue(is_thread_dump_disabled())
        finally:
            if previous is None:
                os.environ.pop(DISABLE_ENV_VAR, None)
            else:
                os.environ[DISABLE_ENV_VAR] = previous


class FaulthandlerHangTimerTests(unittest.TestCase):
    """Уровень, который обязан пережить GIL-дедлок, проверяем на живом таймере."""

    def setUp(self) -> None:
        self._tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tempdir.cleanup)
        self.path = Path(self._tempdir.name) / "nested" / "hangs_faulthandler.log"

    def test_fires_and_writes_thread_stacks(self) -> None:
        timer = FaulthandlerHangTimer(self.path, rest_seconds=0.05)
        self.addCleanup(timer.close)

        timer.arm(0.2)
        time.sleep(0.6)
        timer.disarm()

        text = self.path.read_text(encoding="utf-8")
        self.assertIn("Timeout", text)
        self.assertIn("Thread", text)
        self.assertIn("test_fires_and_writes_thread_stacks", text)

    def test_rearming_postpones_dump(self) -> None:
        timer = FaulthandlerHangTimer(self.path, rest_seconds=0.1)
        self.addCleanup(timer.close)

        # Живой GUI-поток перевзводит таймер каждым биением, поэтому дампа быть
        # не должно, хотя суммарно прошло больше таймаута.
        for _ in range(4):
            timer.arm(0.5)
            time.sleep(0.15)
        timer.disarm()

        self.assertNotIn("Timeout", self.path.read_text(encoding="utf-8"))

    def test_timer_is_left_alone_until_a_thread_started_after_it(self) -> None:
        """Пока Windows не даёт начать новый поток, перевзвод ждал бы с замком Python: стояла вся программа."""
        import faulthandler
        from unittest import mock

        waiting: list = []
        timer = FaulthandlerHangTimer(self.path, rest_seconds=0.25, start_thread_fn=lambda fn, args: waiting.append((fn, args)))
        with mock.patch.object(faulthandler, "dump_traceback_later") as later:
            timer.arm(1.0)
            time.sleep(0.26)
            timer.arm(1.0)
            time.sleep(0.05)
            timer.arm(1.0)
            self.assertEqual(later.call_count, 1)
            self.assertEqual(timer.take_loader_pause(), 0.0)
            fn, args = waiting.pop()
            fn(*args)  # Windows освободилась: поток-метка начал работать
            timer.arm(1.0)
            self.assertEqual(later.call_count, 2)
        self.assertGreater(timer.take_loader_pause(), 0.04)
        self.assertEqual(timer.take_loader_pause(), 0.0)
        # Отмена ждала бы так же: поток, который не начал работать, не отменяется, и файл под ним не закрывается.
        with mock.patch("log.thread_dump.DISARM_WAIT_S", 0.01), \
                mock.patch.object(faulthandler, "cancel_dump_traceback_later") as cancel:
            timer.close()
            cancel.assert_not_called()
            self.assertGreater(timer.written(), 0)
            fn, args = waiting.pop()
            fn(*args)
            timer.close()
            cancel.assert_called_once()
            self.assertEqual(timer.written(), 0)

    def test_rearming_does_not_wait_for_a_dump_being_written(self) -> None:
        """Срок вышел, снимок пишется на занятый диск: взвод ждал бы его с замком Python, и стояла бы вся программа."""
        import subprocess
        import sys

        script = (
            "import os, sys, time\n"
            "from log.thread_dump import FaulthandlerHangTimer\n"
            "timer = FaulthandlerHangTimer(sys.argv[1], rest_seconds=0.05)\n"
            "read, write = os.pipe()\n"  # заполненная труба: запись в неё не кончается, как на вставшем диске
            "os.set_blocking(write, False)\n"
            "try:\n"
            "    while True: os.write(write, b'x' * 4096)\n"
            "except BlockingIOError: pass\n"
            "os.set_blocking(write, True)\n"
            "timer._file = os.fdopen(write, 'wb', buffering=0)\n"
            "timer.arm(0.2); time.sleep(0.6); timer.arm(0.2)\n"
            "print('alive', flush=True); os._exit(0)\n"
        )
        done = subprocess.run([sys.executable, "-c", script, str(self.path)], capture_output=True, text=True, timeout=20,
                              cwd=Path(__file__).parents[1] / "src")
        self.assertEqual(done.stdout.strip(), "alive", done.stderr)

    def test_timer_works_again_after_its_dump_is_written(self) -> None:
        from unittest import mock

        timer = FaulthandlerHangTimer(self.path, rest_seconds=0.05)
        self.addCleanup(timer.close)
        started = time.monotonic()
        timer.arm(0.4)
        self.assertFalse(timer.was_due(started, time.monotonic()))
        time.sleep(0.8)
        with mock.patch("log.thread_dump.DUMP_QUIET_S", 0.2):
            timer.arm(0.4)  # снимок только что записан: может быть, ещё не весь
            self.assertLess(timer._due_at, time.monotonic())
            time.sleep(0.6)
            timer.arm(0.4)
            self.assertGreater(timer._due_at, time.monotonic())
            self.assertTrue(timer.was_due(started, time.monotonic()))  # срок прошёл, хотя таймер уже взведён снова
            time.sleep(0.8)
        self.assertEqual(self.path.read_text(encoding="utf-8").count("Timeout ("), 2)

    def test_the_wait_of_the_watchdog_itself_is_counted(self) -> None:
        import faulthandler
        from unittest import mock

        timer = FaulthandlerHangTimer(self.path)
        with mock.patch.object(faulthandler, "dump_traceback_later", side_effect=lambda *_a, **_k: time.sleep(0.1)):
            timer.arm(5.0)
        self.assertGreaterEqual(timer.take_own_wait(), 0.09)
        self.assertEqual(timer.take_own_wait(), 0.0)

    def test_window_thread_never_asks_for_the_size_of_the_dump(self) -> None:
        """Пока снимок пишется, ответ о размере файла ждёт диска: окно стояло здесь до 22.0.1.139 включительно."""
        import threading

        timer = FaulthandlerHangTimer(self.path, rest_seconds=0.05)
        self.addCleanup(timer.close)
        asked, written = [], timer.written
        timer.written = lambda: (asked.append(threading.get_ident()), written())[1]
        timer.arm(0.3)
        until = time.monotonic() + 1.0
        time.sleep(0.6)
        while time.monotonic() < until:
            timer.arm(0.3)
            time.sleep(0.05)
        self.assertTrue(asked)
        self.assertNotIn(threading.get_ident(), asked)

    def test_live_window_rearms_twice_a_minute(self) -> None:
        """Взвод может остановить всю программу (33 человека из 3042 на 22.0.1.139): за минуту их два, а не тридцать."""
        import faulthandler
        from unittest import mock

        timer = FaulthandlerHangTimer(self.path)
        clock = [1000.0]
        with mock.patch.object(faulthandler, "dump_traceback_later") as later, \
                mock.patch("log.thread_dump.time.monotonic", lambda: clock[0]):
            for _ in range(120):
                timer.arm(8.0)
                timer._thread_started.set()
                clock[0] += 0.5
        self.assertEqual(later.call_count, 2)
        self.assertEqual(later.call_args.args[0], 38.0)  # окну всегда даётся не меньше восьми секунд молчания

    def test_timer_is_not_rearmed_on_every_beat(self) -> None:
        """Каждый взвод — новый поток Windows."""
        import faulthandler
        from unittest import mock

        timer = FaulthandlerHangTimer(self.path)
        self.addCleanup(timer.close)
        with mock.patch.object(faulthandler, "dump_traceback_later") as later:
            for _ in range(10):
                timer.arm(8.0)
                time.sleep(0.01)
            self.assertEqual(later.call_count, 1)

    def test_disarm_before_timeout_prevents_dump(self) -> None:
        timer = FaulthandlerHangTimer(self.path, rest_seconds=0.0)
        self.addCleanup(timer.close)

        timer.arm(0.4)
        timer.disarm()
        time.sleep(0.6)

        self.assertNotIn("Timeout", self.path.read_text(encoding="utf-8"))

    def test_close_is_idempotent(self) -> None:
        timer = FaulthandlerHangTimer(self.path)

        timer.arm(5.0)
        timer.close()
        timer.close()

        self.assertTrue(self.path.exists())


if __name__ == "__main__":
    unittest.main()
