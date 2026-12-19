"""Сторож процессора главного потока (log.gui_cpu_sampler, 2026-12-19)."""

from __future__ import annotations

import collections
import threading
import types

from log.gui_cpu_sampler import _key, report_text, sample_main_thread


def _frame(name, file="page.py", line=10, back=None):
    code = types.SimpleNamespace(co_filename=f"/x/{file}", co_name=name)
    return types.SimpleNamespace(f_code=code, f_lineno=line, f_back=back)


def test_key_names_the_innermost_program_frames_and_idle_is_empty():
    outer = _frame("_poll_events", "page.py", 290)
    inner = _frame("feed_line", "event_view.py", 77, back=outer)
    assert _key(inner) == "event_view.py:feed_line:77 ← page.py:_poll_events:290"
    assert _key(_frame("exec", "main.py", 5)) == ""


def test_sampling_counts_main_thread_frames_and_the_report_reads_well():
    main = threading.main_thread().ident
    busy = _frame("paint", "feed_view.py", 160)
    seq = iter([{main: busy}, {main: busy}, {main: _frame("exec")}, {}] * 50)
    total, counts = sample_main_thread(0.05, 1000, frames=lambda: next(seq))
    assert total > 0 and counts["feed_view.py:paint:160"] > 0
    text = report_text(0.27, "на экране", 100, collections.Counter({"feed_view.py:paint:160": 60, "": 40}))
    assert text.startswith("[GUI CPU] главный поток занял 27% ядра")
    assert "в коде программы 60%" in text and "60.0%  feed_view.py:paint:160" in text
