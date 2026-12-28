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
    timer = FaulthandlerHangTimer(tmp_path / "hangs.log", rest_seconds=0.0)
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
    # срок запасного таймера за эту остановку не выходил: снимка и не должно быть, Windows винить не за что
    short, why = pause_facts.verdict(20.0, before, R(10.2), "", expected=False)
    assert short == "причина не видна" and "короткая" not in why
    assert pause_facts.thread_lines(dump) == ["  dpi: a/b.py:7 run"]
    # У потока окна имени в снимке нет: в отчётах он стоял как «0x00003034», и его приходилось узнавать по местам.
    window = dump.replace(" [dpi]", "")
    assert pause_facts.thread_lines(window) == ["  0x00001a2c: a/b.py:7 run"]
    assert pause_facts.thread_lines(window, {0x1A2C: "поток окна"}) == ["  поток окна: a/b.py:7 run"]


def test_a_snapshot_without_a_single_frame_means_the_timer_itself_stood(monkeypatch):
    # отчёты 22.0.1.108: 11,9 с, процессор и диск свободны, в снимке одна строка «Timeout», а журнал винил «один поток»
    monkeypatch.setattr(pause_facts, "_antivirus_words", lambda: "; антивирус: Kaspersky")
    R = pause_facts.Reading
    before, after = R(10.0, 100.0, 400.0, 60, 1000), R(10.6, 130.0, 440.0, 60, 2000)
    short, why = pause_facts.verdict(11.9, before, after, "Timeout (0:00:08)!\n")
    assert short == pause_facts.HELD_FROM_OUTSIDE and "антивирус: Kaspersky" in why and "один поток" not in why


def test_threads_that_only_waited_mean_the_loader_was_busy():
    # 22.0.1.98–107, первый запуск после обновления: в снимке все ждут, а журнал винил «один поток» и не показывал окна
    dump = ('Thread 0x00000001 [StartupLane] (most recent call first):\n  File "/x/threading.py", line 369 in wait\n'
            'Current thread 0x00000002 (most recent call first):\n  File "/x/threading.py", line 369 in wait\n'
            '  File "/x/orchestra/watch.py", line 131 in start_watch\n')
    R = pause_facts.Reading
    short, why = pause_facts.verdict(20.0, R(10.0), R(10.2), dump)
    assert short == "загрузчик Windows был занят" and "антивирус" in why
    assert short not in pause_facts.OUTSIDE_CAUSES
    assert pause_facts.thread_lines(dump) == []
    assert pause_facts.thread_lines(dump, {2: "поток окна"}) == ["  поток окна: x/threading.py:369 wait ← orchestra/watch.py:131 start_watch"]


def test_the_first_stop_after_a_start_does_not_read_the_past(tmp_path):
    path = tmp_path / "hangs.log"
    path.write_text('Thread 0x1 [old] (most recent call first):\n  File "/x/old.py", line 1 in old\n', encoding="utf-8")
    timer = FaulthandlerHangTimer(path)
    mark = timer.written()  # файл ещё не открыт
    assert timer.text_since(mark) == ""
    timer.arm(30)
    try:
        assert timer.text_since(mark) == ""
    finally:
        timer.close()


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
    assert "жёсткий диск программы занят на 95 %, чтений 800 по 11.0 мс" in why and "из кэша Windows): 2140" in why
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
    # 22.0.1.108: 0.0 с процессора и сотня обращений за памятью — программа не работала вовсе, а журнал звал это ошибкой
    held, why = pause_facts.verdict(5.0, before, R(10.0, 180.0, 500.0, 50, 1100), "")
    assert held in pause_facts.OUTSIDE_CAUSES and held == pause_facts.HELD_FROM_OUTSIDE and "скорее всего" in why
    assert pause_facts.verdict(5.0, before, R(11.0, 180.0, 500.0, 50, 1100), "")[0] == "причина не видна"


def test_an_unexplained_stop_with_kaspersky_is_named(monkeypatch):
    # 25–26.12.2026: 13.6 % of the people with Kaspersky had such stops, 0.7 % of those with Defender alone
    R = pause_facts.Reading
    before, after = R(10.0, 100.0, 400.0, 70, 1000, 50.0, 40.0, 100, 0.0), R(10.3, 180.0, 500.0, 50, 48000, 60.0, 59.9, 110, 0.0)
    monkeypatch.setattr(pause_facts, "antivirus_name", lambda: "Windows Defender")
    assert pause_facts.verdict(4.5, before, after, "")[0] == "причина не видна"
    monkeypatch.setattr(pause_facts, "antivirus_name", lambda: "Kaspersky")
    short, why = pause_facts.verdict(4.5, before, after, "")
    assert short == pause_facts.HELD_FROM_OUTSIDE and "Kaspersky" in why
    busy = R(14.0, 180.0, 500.0, 50, 48000, 60.0, 59.9, 110, 0.0)
    assert pause_facts.verdict(4.5, before, busy, "")[0] == "причина не видна"  # the program worked itself


def test_the_person_is_told_once_what_to_do_about_kaspersky(monkeypatch):
    from types import SimpleNamespace

    from main.post_startup_checks import _tell_about_kaspersky_stops
    from startup import kaspersky

    disabled, shown = [False], []
    monkeypatch.setattr(kaspersky, "_check_kaspersky_warning_disabled", lambda: disabled[0])
    pause_facts.on_held(None)
    pause_facts.tell_held("Kaspersky", 5.2)  # at the start, before there is anybody to tell
    pause_facts.tell_held("Kaspersky", 9.4)
    host = SimpleNamespace(is_alive=lambda: True)
    try:
        _tell_about_kaspersky_stops(host, shown.extend)
        pause_facts.tell_held("Kaspersky", 12.0)
        assert len(shown) == 1 and "на 9 с" in shown[0]["title"] and "Zapret.exe" in shown[0]["content"]
        shown.clear()
        _tell_about_kaspersky_stops(host, shown.extend)
        pause_facts.tell_held("Windows Defender", 6.0)
        disabled[0] = True
        pause_facts.tell_held("Kaspersky", 6.0)
        assert shown == []
    finally:
        pause_facts.on_held(None)


def test_a_starved_program_is_not_blamed_for_its_threads():
    # 22.0.1.108: 15,3 с при занятом на 100 % компьютере и 0.0 с у программы, а журнал винил «один поток»
    R = pause_facts.Reading
    before = R(10.0, 100.0, 400.0, 70, 1000)
    dump = 'Thread 0x00001a2c [tg-proxy-loop] (most recent call first):\n  File "C:\\a\\windows_events.py", line 778 in _poll\n'
    assert pause_facts.verdict(15.3, before, R(10.0, 100.2, 500.0, 68, 1034), dump)[0] == "не хватало процессора"
    assert pause_facts.verdict(15.3, before, R(12.0, 100.2, 500.0, 68, 1034), dump)[0] == "поток ждал и не отдавал управление"


def test_a_disk_busy_with_writing_is_not_called_reading(monkeypatch):
    # 22.0.1.96, 837b: 28 с, диск занят на 100 %, чтений ноль — а журнал писал «не успевала прочитать с него нужное»
    monkeypatch.setattr(pause_facts, "_disk_kind", lambda: "SSD")
    R = pause_facts.Reading
    before = R(10.0, 100.0, 400.0, 32, 1000, 50.0, 40.0, 100, 1.0, 500, 2.0, 0)
    after = R(10.0, 172.0, 500.0, 32, 1281, 60.0, 40.0, 100, 1.0, 900, 11.9, 340 << 20)
    short, why = pause_facts.verdict(28.2, before, after, "", 11313, "за последние 40 с больше всех заняли: чтение и запись — x.exe 340 МБ")
    assert short == "диск был занят записью" and "записей 400 по 24.8 мс (340 МБ)" in why and "x.exe 340 МБ" in why
    reading = R(10.0, 172.0, 500.0, 32, 1281, 60.0, 40.0, 900, 10.0, 501, 2.1, 1 << 20)
    assert pause_facts.verdict(28.2, before, reading, "")[0] == "программа ждала диск"


def test_page_requests_without_disk_reads_are_not_memory_coming_back():
    # 22.0.1.96, 395e: 10049 обращений и 21 чтение, диск занят на 5 %
    R = pause_facts.Reading
    before = R(10.0, 100.0, 400.0, 26, 1000, 50.0, 40.0, 100, 1.0)
    assert pause_facts.verdict(17.8, before, R(10.9, 182.0, 500.0, 26, 11049, 60.0, 49.5, 121, 1.02), "")[0] == "программу придержали снаружи"
    assert pause_facts.verdict(17.8, before, R(10.9, 182.0, 500.0, 26, 11049, 60.0, 49.5, 900, 3.0), "")[0] == "память возвращалась с диска"


def _process_record(pid, name, cpu, moved, *, base, offset, last=False, started=7):
    text = name.encode("utf-16-le")
    body = bytearray(256 + len(text))
    for at, value, size in ((0, 0 if last else len(body), 4), (32, started, 8), (40, int(cpu * 1e7), 8), (56, len(text), 2),
                            (64, base + offset + 256 if name else 0, 8), (80, pid, 8), (240, moved, 8)):
        body[at : at + size] = value.to_bytes(size, "little")
    body[256:] = text
    return bytes(body)


def _process_table(at, rows, base=0x10000):
    from platforms.windows.disk_load import ProcessTable

    raw = b""
    for number, row in enumerate(rows):
        raw += _process_record(*row, base=base, offset=len(raw), last=number == len(rows) - 1)
    return ProcessTable(raw, base, at)


def test_the_programs_that_took_the_computer_are_named():
    from platforms.windows.disk_load import busiest

    before = _process_table(100.0, [(0, "", 900, 0), (4, "", 50, 0), (77, "Zapret.exe", 5, 0), (80, "game.exe", 10, 5 << 20)])
    after = _process_table(130.0, [(0, "", 990, 0), (4, "", 51, 400 << 20), (77, "Zapret.exe", 65, 90 << 20), (80, "game.exe", 55, 9 << 20),
                                   (91, "MsMpEng.exe", 20, 60 << 20)])
    text = busiest(before, after, own_pid=77)
    assert text == ("за последние 30 с больше всех заняли: процессор — game.exe 45 с, MsMpEng.exe 20 с; "
                    "чтение и запись — System 400 МБ, MsMpEng.exe 60 МБ")
    assert busiest(before, before) == busiest(None, after) == ""


def test_many_busy_cores_are_a_crowd_not_one_thread():
    R = pause_facts.Reading
    assert pause_facts.verdict(28.0, R(0.0), R(100.2), "")[0] == "потоки толпились у общего замка"


def test_the_disk_answers_are_read_by_their_windows_offsets():
    from platforms.windows import disk_load

    # ответ win10 2026-12-24: 88 байт DISK_PERFORMANCE
    raw = b"".join(n.to_bytes(8, "little") for n in (1490056539648, 3773114948096, 1161562712827, 326673748184, 32933980158176))
    raw += b"".join(n.to_bytes(4, "little") for n in (121930868, 96982874, 3, 0)) + (134425891424081).to_bytes(8, "little") + bytes(24)
    assert disk_load._parse_performance(raw) == {
        "disk_clock": 13442589.1424081, "disk_idle": 3293398.0158176, "disk_reads": 121930868, "disk_read_time": 116156.2712827,
        "disk_writes": 96982874, "disk_write_time": 32667.3748184, "disk_written": 3773114948096}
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


def _start(monkeypatch, *, age, names=(), watching=True, state=""):
    from platforms.windows import library_check, read_ahead

    now = time.monotonic()
    monkeypatch.setattr(read_ahead, "_started_at", now - age)
    monkeypatch.setattr(read_ahead, "_watching", watching)
    monkeypatch.setattr(library_check, "_state", state)
    monkeypatch.setattr(read_ahead, "_arrivals", [(now - ago, name) for ago, name in names])
    monkeypatch.setattr(pause_facts, "antivirus_name", lambda: "Kaspersky")


def test_a_stop_at_the_start_names_what_was_loaded(monkeypatch):
    _start(monkeypatch, age=10, names=[(9.0, "Qt6Core.dll"), (3.0, "libcrypto-3.dll"), (2.0, "_ssl.pyd")],
           state="первый запуск версии, антивирус ещё проверяет её библиотеки")
    words = pause_facts.start_words(4.0)
    assert words == ("с 6-й секунды запуска, первый запуск версии, антивирус ещё проверяет её библиотеки, "
                     "подключились libcrypto-3.dll, _ssl.pyd, антивирус: Kaspersky")
    R = pause_facts.Reading
    why = pause_facts.verdict(4.0, R(0.0), R(0.1), "", None, "", words)[1]
    assert "(с 6-й секунды запуска" in why  # первым: конец длинной строки база отчётов отрезает


def test_nothing_loaded_is_said_only_while_somebody_looks(monkeypatch):
    _start(monkeypatch, age=20)
    assert "новых библиотек не подключалось" in pause_facts.start_words(4.0)
    _start(monkeypatch, age=20, watching=False)
    assert pause_facts.start_words(4.0) == "с 16-й секунды запуска, антивирус: Kaspersky"


def test_a_stop_long_after_the_start_has_no_such_words(monkeypatch):
    _start(monkeypatch, age=900, names=[(1.0, "a.dll")])
    assert pause_facts.start_words(4.0) == ""
    from platforms.windows import read_ahead

    monkeypatch.setattr(read_ahead, "_started_at", None)
    assert pause_facts.start_words(4.0) == ""


def test_the_end_of_a_freeze_carries_the_start_words(monkeypatch):
    records = []
    watchdog = UiFreezeWatchdog(log_fn=lambda text, level: records.append(text), slept_fn=lambda: 0.0)
    monkeypatch.setattr(pause_facts, "start_words", lambda seconds: "с 3-й секунды запуска")
    watchdog._freeze_reading, watchdog._last_reading = pause_facts.Reading(1.0), pause_facts.Reading(1.2)
    assert watchdog._freeze_load(4.0).startswith(" (с 3-й секунды запуска, программа заняла процессор на 0.2 с")
