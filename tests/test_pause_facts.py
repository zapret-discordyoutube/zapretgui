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


def test_a_slow_disk_is_named_with_its_numbers(monkeypatch):
    # 2026-12-24: 896 остановок из 2296 были при свободном процессоре, а про диск журнал молчал
    monkeypatch.setattr(pause_facts, "_disk_kind", lambda: "жёсткий диск")
    R = pause_facts.Reading
    before = R(10.0, 100.0, 400.0, 70, 1000, disk_clock=50.0, disk_idle=40.0, disk_reads=100, disk_read_time=1.0)
    after = R(10.1, 199.0, 500.0, 77, 1450, disk_clock=60.0, disk_idle=40.5, disk_reads=900, disk_read_time=9.8)
    dump = 'Thread 0x00001a2c [dpi] (most recent call first):\n  File "C:\\a\\b.py", line 7 in run\n'
    short, why = pause_facts.verdict(10.0, before, after, dump, waits=2140)
    assert short == "программа ждала диск"
    assert "жёсткий диск программы занят на 95 %, чтений 800 по 11.0 мс" in why and "из кэша Windows) 2140 раз" in why
    assert pause_facts.verdict(10.0, before, after, "")[0] == "программа ждала диск"
    calm = R(10.1, 199.0, 500.0, 77, 1450, disk_clock=60.0, disk_idle=49.9, disk_reads=100, disk_read_time=1.0)
    assert pause_facts.verdict(10.0, before, calm, dump)[0] == "поток ждал и не отдавал управление"


def test_a_snapshot_taken_on_waking_up_names_no_thread():
    # отчёты 22.0.1.95: в снимке окно стоит в перевзводе самого сторожа, а журнал писал «один поток чего-то ждал»
    R = pause_facts.Reading
    before = R(10.0, 100.0, 400.0, 70, 1000)
    dump = ('Thread 0x00001a2c [dpi] (most recent call first):\n  File "C:\\a\\b.py", line 7 in run\n\n'
            'Thread 0x00000b10 (most recent call first):\n  File "C:\\Zapret\\log\\thread_dump.py", line 159 in arm\n'
            '  File "C:\\Zapret\\ui\\ui_freeze_watchdog.py", line 519 in _arm_native_timer\n')
    assert pause_facts.verdict(16.3, before, R(10.1, 180.0, 500.0, 61, 1100), dump)[0] == "программу придержали снаружи"
    assert pause_facts.verdict(9.1, before, R(10.1, 100.5, 500.0, 95, 1100), dump)[0] == "не хватало процессора"
    held = dump.replace("in arm", "in close")
    assert pause_facts.verdict(16.3, before, R(10.1, 180.0, 500.0, 61, 1100), held)[0] == "поток ждал и не отдавал управление"


def test_a_short_stop_is_explained_by_the_measurements_too():
    # 22.0.1.95: «причина не видна», а рядом «компьютер занят на 100 %, память занята на 93 %»
    R = pause_facts.Reading
    before = R(10.0, 100.0, 400.0, 70, 1000)
    assert pause_facts.verdict(5.6, before, R(10.0, 100.0, 500.0, 93, 1464), "")[0] == "не хватало процессора"
    short, why = pause_facts.verdict(4.7, before, R(10.0, 127.0, 500.0, 96, 1075), "")
    assert short == "не хватало памяти" and "остановка короткая" in why and "память занята на 96 %" in why
    assert pause_facts.verdict(9.0, before, R(11.3, 162.0, 500.0, 55, 34613), "")[0] == "память возвращалась с диска"
    assert pause_facts.verdict(5.0, before, R(10.0, 180.0, 500.0, 50, 1100), "")[0] == "причина не видна"


def test_many_busy_cores_are_a_crowd_not_one_thread():
    R = pause_facts.Reading
    assert pause_facts.verdict(28.0, R(0.0), R(100.2), "")[0] == "потоки толпились у общего замка"


def test_the_disk_answers_are_read_by_their_windows_offsets():
    from platforms.windows import disk_load

    # ответ win10 2026-12-24: 88 байт DISK_PERFORMANCE
    raw = b"".join(n.to_bytes(8, "little") for n in (1490056539648, 3773114948096, 1161562712827, 326673748184, 32933980158176))
    raw += b"".join(n.to_bytes(4, "little") for n in (121930868, 96982874, 3, 0)) + (134425891424081).to_bytes(8, "little") + bytes(24)
    assert disk_load._parse_performance(raw) == {
        "disk_clock": 13442589.1424081, "disk_idle": 3293398.0158176, "disk_reads": 121930868, "disk_read_time": 116156.2712827}
    assert disk_load._parse_performance(b"") == {}
    head = bytes.fromhex("0c0000000c000000")
    assert disk_load._parse_seek_penalty(head + b"\x01\0\0\0") == "жёсткий диск"
    assert disk_load._parse_seek_penalty(head + b"\0\0\0\0") == "SSD" and disk_load._parse_seek_penalty(b"") == ""

    def record(step, faults, pid):
        body = bytearray(96)
        body[0:4], body[16:20], body[80:88] = step.to_bytes(4, "little"), faults.to_bytes(4, "little"), pid.to_bytes(8, "little")
        return bytes(body)

    table = record(96, 5, 4) + record(0, 2140, 777)
    assert disk_load._own_hard_faults(table, 777) == 2140 and disk_load._own_hard_faults(table, 9) is None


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
