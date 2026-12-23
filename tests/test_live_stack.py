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
