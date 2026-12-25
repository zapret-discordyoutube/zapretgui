"""Наблюдатель за блокировками интерфейса."""

from __future__ import annotations

import threading
import time
import unittest


class UiFreezeWatchdogTests(unittest.TestCase):
    def _build(self, **kwargs):
        from PyQt6.QtWidgets import QApplication

        from ui.ui_freeze_watchdog import UiFreezeWatchdog

        QApplication.instance() or QApplication([])
        records: list[tuple[str, str]] = []
        watchdog = UiFreezeWatchdog(
            freeze_threshold_seconds=kwargs.pop("freeze_threshold_seconds", 0.3),
            repeat_seconds=kwargs.pop("repeat_seconds", 1.0),
            log_fn=lambda message, level: records.append((message, level)),
            stack_fn=lambda: "  File \"page.py\", line 1, in run\n    blocking_call()",
            **kwargs,
        )
        self.addCleanup(watchdog.stop)
        return watchdog, records

    def test_quiet_while_event_loop_answers(self) -> None:
        watchdog, records = self._build()
        watchdog.beat()
        watchdog.check_once()
        self.assertEqual(records, [])

    def test_reports_freeze_with_gui_stack(self) -> None:
        watchdog, records = self._build(freeze_threshold_seconds=0.2)

        watchdog.beat()
        time.sleep(0.35)
        stall = watchdog.check_once()

        self.assertGreaterEqual(stall, 0.2)
        self.assertEqual(len(records), 1)
        message, level = records[0]
        self.assertIn("Интерфейс не отвечает", message)
        self.assertIn("blocking_call()", message)
        # предупреждение — в конце, когда известно, программа ли виновата
        self.assertEqual(level, "INFO")

    def test_reports_recovery_with_duration(self) -> None:
        watchdog, records = self._build(freeze_threshold_seconds=0.2)

        watchdog.beat()
        time.sleep(0.35)
        watchdog.check_once()
        watchdog.beat()
        watchdog.check_once()

        self.assertEqual(len(records), 2)
        self.assertIn("теперь отвечает", records[1][0])
        self.assertIn("WARNING", records[1][1])
        self.assertGreater(watchdog.longest_freeze_seconds, 0.0)

    def test_recovery_tells_how_busy_the_program_was(self) -> None:
        from log.pause_facts import Reading

        watchdog, records = self._build(freeze_threshold_seconds=0.2)
        watchdog.beat()
        time.sleep(0.3)
        watchdog._last_reading = Reading(10.0, 100.0, 200.0, 40, 1000)
        watchdog.check_once()
        watchdog.beat()
        watchdog._last_reading = Reading(10.1, 109.0, 210.0, 40, 1500)
        watchdog.check_once()
        text = records[1][0]
        self.assertIn("программа заняла процессор на 0.1 с, весь компьютер был занят на 10 %", text)
        self.assertIn("обращений за памятью 500", text)

    def _freeze(self, before, after, *, hidden=False):
        watchdog, records = self._build(freeze_threshold_seconds=2.0, window_shown_fn=lambda: not hidden)
        watchdog._last_beat = 100.0
        watchdog._readings.append((99.9, before))
        watchdog._last_reading = after
        watchdog.check_once(now=102.1)
        watchdog._last_beat = 103.0
        watchdog.check_once(now=103.1)
        return records

    def test_only_a_freeze_of_our_own_is_a_warning(self) -> None:
        from log.pause_facts import Reading

        # часы компьютера идут по ядрам: за 3 секунды набежало 12
        start = Reading(10.0, 100.0, 200.0, 40, 1000, 50.0, 40.0, 0, 0.0, 0, 0.0, 0)
        quiet = Reading(10.1, 111.0, 212.0, 40, 1100, 53.0, 43.0, 1, 0.0, 0, 0.0, 0)
        disk = Reading(10.1, 111.0, 212.0, 40, 1100, 53.0, 40.1, 300, 2.8, 0, 0.0, 0)
        others = Reading(10.1, 100.1, 212.0, 40, 1100, 53.0, 43.0, 1, 0.0, 0, 0.0, 0)
        ours = Reading(12.9, 100.1, 212.0, 40, 1100, 53.0, 43.0, 1, 0.0, 0, 0.0, 0)
        self.assertEqual([level for _t, level in self._freeze(start, quiet)], ["INFO", "⚠ WARNING"])
        self.assertEqual([level for _t, level in self._freeze(start, ours)], ["INFO", "⚠ WARNING"])
        for after, words in ((disk, "программа ждала диск"), (others, "не хватало процессора")):
            records = self._freeze(start, after)
            self.assertEqual([level for _t, level in records], ["INFO", "INFO"])
            self.assertIn(words, records[1][0])
        records = self._freeze(start, quiet, hidden=True)
        self.assertEqual(records[1][1], "INFO")
        self.assertIn("окно было скрыто", records[1][0])

    def test_the_freeze_is_measured_from_its_beginning(self) -> None:
        from log.pause_facts import Reading

        # 22.0.1.107 считала с того мига, когда заморозка замечена, и писала «заняла процессор на 0.0 с»
        start = Reading(10.0, 100.0, 200.0, 40, 1000)
        text = self._freeze(start, Reading(12.5, 109.0, 212.0, 40, 1500))[1][0]
        self.assertIn("программа заняла процессор на 2.5 с", text)

    def test_long_freeze_reported_repeatedly_but_throttled(self) -> None:
        watchdog, records = self._build(freeze_threshold_seconds=0.2, repeat_seconds=0.4)

        watchdog.beat()
        time.sleep(0.3)
        watchdog.check_once()          # первый отчёт
        watchdog.check_once()          # ещё рано для повтора
        self.assertEqual(len(records), 1)

        time.sleep(0.45)
        watchdog.check_once()          # прошёл repeat_seconds
        self.assertEqual(len(records), 2)
        self.assertIn("всё ещё не отвечает", records[1][0])

    def _ticks(self, slept_by_moment, moments):
        """Шаги фонового потока в заданные моменты; окно отвечает только в первый."""
        uploads = []
        watchdog, records = self._build(
            freeze_threshold_seconds=2.0, slept_fn=lambda: slept_by_moment[len(seen) - 1], busy_threads_fn=lambda: "")
        watchdog._request_upload = lambda stall, where: uploads.append((round(stall, 1), where))
        seen: list[float] = []
        watchdog._last_beat = moments[0]
        for moment in moments:
            seen.append(moment)
            watchdog.tick(now=moment)
        return records, uploads

    def test_sleep_of_the_computer_is_not_a_frozen_window(self) -> None:
        # автоотчёты 2026-12-22: 101 журнал «зависание» из 130 — ноутбук просто спал
        records, uploads = self._ticks([0.0, 0.0, 4200.0, 4200.0], [100.0, 100.5, 4305.0, 4305.5])
        self.assertEqual([text for text, _level in records], ["Компьютер спал 1 ч 10 мин, программа продолжает работу"])
        self.assertEqual(uploads, [])

    def test_a_pause_of_the_whole_program_is_named_and_sent_apart(self) -> None:
        records, uploads = self._ticks([0.0, 0.0, 0.0], [100.0, 100.5, 112.5])
        self.assertEqual(len(records), 1)
        self.assertIn("Вся программа стояла 12.0с", records[0][0])
        self.assertEqual(uploads, [(12.0, ["вся программа стояла", "программу остановила Windows"])])
        records, uploads = self._ticks([None, None, None], [100.0, 100.5, 700.0])
        self.assertIn("Windows приостановила программу на 9 мин", records[0][0])
        self.assertEqual(uploads, [])

    def test_a_window_that_stands_alone_is_still_reported(self) -> None:
        # окно стоит 10 секунд: журнал уходит один раз, на восьмой (раньше — только с двенадцатой)
        moments = [100.0 + i * 0.5 for i in range(21)]
        records, uploads = self._ticks([0.0] * 21, moments)
        self.assertIn("Интерфейс не отвечает", records[0][0])
        self.assertEqual([stall for stall, _where in uploads], [8.0])

    def test_background_loop_detects_blocked_gui_thread(self) -> None:
        watchdog, records = self._build(heartbeat_interval_ms=50, freeze_threshold_seconds=0.2)
        watchdog.start()
        self.addCleanup(watchdog.stop)

        # Наблюдатель живёт в своём потоке: heartbeat не приходит, потому что
        # GUI-поток «занят» и не крутит event loop.
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and not records:
            time.sleep(0.05)

        self.assertTrue(records, "watchdog не заметил остановку event loop")
        self.assertIn("Интерфейс не отвечает", records[0][0])

    def test_gui_stack_snapshot_contains_frames(self) -> None:
        from ui.ui_freeze_watchdog import _format_gui_stack
        from core.background.ui_thread_guard import mark_gui_thread, reset_gui_thread_marker

        reset_gui_thread_marker()
        self.addCleanup(reset_gui_thread_marker)
        mark_gui_thread()

        captured: list[str] = []
        thread = threading.Thread(target=lambda: captured.append(_format_gui_stack()))
        thread.start()
        thread.join(5)

        self.assertTrue(captured)
        self.assertIn("test_gui_stack_snapshot_contains_frames", captured[0])


if __name__ == "__main__":
    unittest.main()


class BusyThreadsReportTests(unittest.TestCase):
    def test_freeze_message_names_what_other_threads_are_doing(self) -> None:
        # Заморозку обычно вызывает чужой поток: в сообщении должно быть видно, чем он занят,
        # причём потоки, стоящие в одной строке кода, идут одной записью со счётчиком.
        import threading

        from ui import ui_freeze_watchdog as module

        import time

        gate = threading.Lock()
        gate.acquire()
        started = threading.Semaphore(0)

        def crunch() -> None:
            started.release()
            gate.acquire()
            gate.release()

        workers = [threading.Thread(target=crunch, name=f"числодробилка-{n}") for n in range(3)]
        for worker in workers:
            worker.start()
        try:
            for _worker in workers:
                started.acquire()
            # Все трое должны дойти до одной и той же строки — ожидания замка.
            time.sleep(0.05)
            text = module._format_busy_threads()
        finally:
            gate.release()
            for worker in workers:
                worker.join()

        lines = [line for line in text.splitlines() if "crunch" in line]
        self.assertEqual(len(lines), 1)
        self.assertIn("3 потоков", lines[0])

        logged: list[str] = []
        watchdog = module.UiFreezeWatchdog(log_fn=lambda message, _level: logged.append(message))
        watchdog._busy_threads_fn = lambda: "  поток: файл.py:1 работа"
        watchdog._report_freeze_started(3.0)
        self.assertIn("Занятые фоновые потоки", logged[0])


class FreezeSamplesTests(unittest.TestCase):
    def test_end_of_freeze_tells_where_the_gui_thread_spent_the_time(self) -> None:
        # Один стек в начале заморозки — случайное место. Замеры на каждом шаге
        # показывают, на что ушли секунды: самое частое место идёт первым.
        from ui import ui_freeze_watchdog as module

        logged: list[str] = []
        places = iter(["а.py:1 тяжёлое", "а.py:1 тяжёлое", "б.py:2 мелочь", "а.py:1 тяжёлое"])
        watchdog = module.UiFreezeWatchdog(
            log_fn=lambda message, _level: logged.append(message),
            stack_fn=lambda: "стек",
            busy_threads_fn=lambda: "",
            sample_fn=lambda: next(places),
            native_timer=object(),
        )
        watchdog.beat = lambda: None
        watchdog._last_beat = 100.0
        for moment in (103.0, 103.5, 104.0, 104.5):
            watchdog.check_once(now=moment)
        watchdog._last_beat = 104.9
        watchdog.check_once(now=105.0)

        ended = logged[-1]
        self.assertIn("Где стоял поток окна", ended)
        self.assertLess(ended.index("3 из 4: а.py:1 тяжёлое"), ended.index("1 из 4: б.py:2 мелочь"))
        # Следующая заморозка начинает счёт заново.
        self.assertEqual(watchdog._samples, {})
