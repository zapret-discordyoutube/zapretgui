"""Сторож процессора главного потока (log.gui_cpu_sampler, 2026-12-19)."""

from __future__ import annotations

import collections
import threading
import time

from log.gui_cpu_sampler import _key, main_thread_cpu, report_text, sample_main_thread


def test_key_names_the_innermost_program_frames_and_idle_is_empty():
    assert _key([("/x/event_view.py", 77, "feed_line"), ("/x/page.py", 290, "_poll_events")]) == "event_view.py:feed_line:77 ← page.py:_poll_events:290"
    assert _key([("/x/main.py", 5, "exec")]) == "" and _key([]) == ""


def test_sampling_counts_main_thread_frames_and_the_report_reads_well():
    busy = [("/x/feed_view.py", 160, "paint")]
    seq = iter([busy, busy, [("/x/main.py", 5, "exec")], []] * 50)
    total, counts = sample_main_thread(0.05, 1000, places=lambda ident, depth: next(seq))
    assert total > 0 and counts["feed_view.py:paint:160"] > 0
    text = report_text(0.27, "на экране", 100, collections.Counter({"feed_view.py:paint:160": 60, "": 40}))
    assert text.startswith("[GUI CPU] главный поток занял 27% ядра")
    assert "в коде программы 60%" in text and "60.0%  feed_view.py:paint:160" in text


def test_main_thread_time_is_asked_for_one_thread_without_psutil(monkeypatch):
    """psutil перечислял потоки всей системы, не отпуская замок Python: на нём стояла вся программа (2026-12-24)."""
    import sys

    monkeypatch.setitem(sys.modules, "psutil", None)
    before = main_thread_cpu()
    assert before is not None
    end = time.monotonic() + 0.2
    while time.monotonic() < end:
        pass
    seen: list[float] = []
    asker = threading.Thread(target=lambda: seen.append(main_thread_cpu()))
    asker.start()
    asker.join()
    assert 0.1 < seen[0] - before < 5.0
