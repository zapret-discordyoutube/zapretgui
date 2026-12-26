"""Стек живого чужого потока (log.live_stack): берётся одним вызовом, поток в это время работает дальше."""

from __future__ import annotations

import inspect
import sys
import threading
import traceback

from log.live_stack import all_thread_places, format_places, places_from, thread_places


def _deep(n):
    return _deep(n - 1) if n else inspect.currentframe()


def test_places_are_those_of_the_standard_library():
    frame = _deep(5)
    # Одной строкой: кадр самого теста живой, и номер его строки меняется от вызова к вызову.
    expected, places = [(f.f_code.co_filename, line, f.f_code.co_name) for f, line in traceback.walk_stack(frame)], places_from(frame)
    assert places == expected
    assert places_from(frame, 3) == expected[:3]  # три верхних кадра принадлежат _deep и стоят на месте
    assert places_from(frame, 1) == expected[:1]
    assert places_from(None) == [] and thread_places(-1) == []
    assert "".join(format_places(places_from(frame))).split("\n")[-3].endswith("in _deep")


def test_a_working_thread_can_be_watched():
    stop = threading.Event()

    def work():
        while not stop.is_set():
            _deep(20)

    worker = threading.Thread(target=work, daemon=True)
    interval = sys.getswitchinterval()
    sys.setswitchinterval(1e-5)
    worker.start()
    try:
        for _ in range(3000):
            places = thread_places(worker.ident)
            assert places and places[-1][2] == "_bootstrap"
        assert worker.ident in all_thread_places(1)
    finally:
        sys.setswitchinterval(interval)
        stop.set()
        worker.join(5)


def test_a_run_from_source_never_holds_a_frame_of_another_thread(monkeypatch):
    # 2026-12-26: a held frame kept the QPainter of paintEvent alive, Qt died within seconds (Linux 3.13, Windows 3.14)
    monkeypatch.setattr(sys, "_current_frames", lambda: 1 / 0)
    stop = threading.Event()
    worker = threading.Thread(target=stop.wait, daemon=True)
    worker.start()
    try:
        places = thread_places(worker.ident)
        assert places[-1][2] == "_bootstrap" and any(function == "wait" and line > 0 for _file, line, function in places)
        assert len(thread_places(worker.ident, 2)) == 2
        assert {threading.get_ident(), worker.ident} <= set(all_thread_places())
    finally:
        stop.set()
        worker.join(5)


def test_the_words_of_faulthandler_are_read():
    from log.live_stack import places_from_dump

    text = (
        "Thread 0x00000bb8 [UiFreezeWatchdog] (most recent call first):\n"
        '  File "C:\\Zapret\\Dev\\x (1).py", line 531 in abspath\n  File "a.py", line ??? in <module>\n  ...\n\n'
        'Current thread 0x000016cc (most recent call first):\n  File "b.py", line 2 in run\n'
    )
    assert places_from_dump(text) == {
        0xBB8: [("C:\\Zapret\\Dev\\x (1).py", 531, "abspath"), ("a.py", 0, "<module>")],
        0x16CC: [("b.py", 2, "run")],
    }
    assert places_from_dump(text, 1)[0xBB8] == [("C:\\Zapret\\Dev\\x (1).py", 531, "abspath")]
