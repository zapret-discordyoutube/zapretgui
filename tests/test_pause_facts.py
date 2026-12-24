"""Полная остановка программы (2026-12-22): 120 отчётов из 626 не говорили, почему она стояла."""

import ctypes
import sys
import threading
import time

from log import pause_facts
from log.thread_dump import FaulthandlerHangTimer
from ui.ui_freeze_watchdog import UiFreezeWatchdog


def _hold_the_python_lock(seconds: float) -> None:
    """Настоящая остановка: вызов через PyDLL не отпускает общий замок Python, и стоят все потоки."""
    if sys.platform == "win32":
        ctypes.PyDLL("kernel32").Sleep(int(seconds * 1000))
    else:
        ctypes.PyDLL(None).usleep(int(seconds * 1_000_000))


def test_the_snapshot_taken_during_a_real_stop_names_the_guilty_place(tmp_path):
    timer = FaulthandlerHangTimer(tmp_path / "hangs.log")
    timer.arm(0.3)
    before, mark = pause_facts.read(), timer.written()
    assert mark > 0
    idle = threading.Thread(target=threading.Event().wait, args=(2.0,), daemon=True)
    idle.start()
    try:
        _hold_the_python_lock(1.0)
        dump = timer.text_since(mark)
    finally:
        timer.close()
    lines = pause_facts.thread_lines(dump)
    assert any("test_pause_facts.py" in line and "_hold_the_python_lock" in line for line in lines), dump
    assert not any("threading.py" in line.split(" ← ")[0] for line in lines), lines
    short, _why = pause_facts.verdict(1.0, before, pause_facts.read(), dump)
    assert short == "поток ждал и не отдавал управление"


def test_three_reasons_are_told_apart():
    R = pause_facts.Reading
    before = R(10.0, system_idle=100.0, system_total=400.0, memory_percent=50)
    dump = 'Thread 0x00001a2c [dpi] (most recent call first):\n  File "C:\\Zapret\\Dev\\_internal\\a\\b.py", line 7 in run\n'
    counted = pause_facts.verdict(20.0, before, R(29.0, 160.0, 480.0, 61), dump)
    assert counted[0] == "поток считал и не отдавал управление"
    assert "программа заняла процессор на 19.0 с" in counted[1] and "занят на 25 %" in counted[1] and "память занята на 61 %" in counted[1]
    assert pause_facts.verdict(20.0, before, R(10.2), dump)[0] == "поток ждал и не отдавал управление"
    assert pause_facts.verdict(20.0, before, R(10.2), "")[0] == "программу остановила Windows"
    assert pause_facts.verdict(5.0, before, R(10.2), "")[0] == "причина не видна"
    assert pause_facts.thread_lines(dump) == ["  dpi: a/b.py:7 run"]
    # У потока окна имени в снимке нет: в отчётах он стоял как «0x00003034», и его приходилось узнавать по местам.
    window = dump.replace(" [dpi]", "")
    assert pause_facts.thread_lines(window) == ["  0x00001a2c: a/b.py:7 run"]
    assert pause_facts.thread_lines(window, {0x1A2C: "поток окна"}) == ["  поток окна: a/b.py:7 run"]


def test_a_stop_from_outside_is_explained_by_the_measurements():
    # 2026-12-22, 22.0.1.73: 30 s with the computer 1 % busy, and the log still blamed the processor first
    R = pause_facts.Reading
    before = R(10.0, 100.0, 400.0, 70, 1000)

    def why(idle, faults):
        return pause_facts.verdict(30.0, before, R(10.0, 100.0 + idle, 500.0, 77, faults), "")

    assert why(99.0, 1040)[0] == "программу придержали снаружи" and "обращений за памятью 40" in why(99.0, 1040)[1]
    assert why(99.0, 12000)[0] == "память возвращалась с диска"
    assert why(5.0, 1040)[0] == "не хватало процессора"


def test_the_watchdog_writes_the_snapshot_into_the_log(monkeypatch):
    class Timer:
        text = ""

        def written(self):
            return len(self.text)

        def text_since(self, offset):
            return self.text[offset:]

        def arm(self, _seconds):
            pass

    records, uploads, timer = [], [], Timer()
    watchdog = UiFreezeWatchdog(log_fn=lambda text, level: records.append(text), native_timer=timer, slept_fn=lambda: 0.0)
    monkeypatch.setattr(watchdog, "_request_upload", lambda stall, where: uploads.append(where))
    start = time.monotonic()
    timer.text = 'Thread 0x1 [old] (most recent call first):\n  File "/x/old.py", line 1 in old\n'
    watchdog.tick(now=start)
    watchdog.tick(now=start + 0.5)
    timer.text += 'Timeout (0:00:08)!\nThread 0x2 [dpi] (most recent call first):\n  File "/x/y/launch.py", line 9 in open_driver\n'
    watchdog.tick(now=start + 15.5)
    assert "Вся программа стояла 15.0с" in records[0] and "dpi: y/launch.py:9 open_driver" in records[0]
    assert "old.py" not in records[0]
    assert uploads == [["вся программа стояла", "поток ждал и не отдавал управление"]]
