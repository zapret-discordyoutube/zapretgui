"""Журнал оркестратора говорит, сколько движок и программа записали на диск (жалоба «движок ест SSD», 24.12.2026)."""

import os

from orchestra.disk_use import DiskUse, written


def test_the_line_counts_from_the_previous_one_and_survives_a_closed_engine():
    now = {5: (0, 0), 9: (50 << 20, 100)}
    use = DiskUse(ask=now.get, own_pid=9)
    use.start(5)
    now[5], now[9] = (6 << 20, 300), (51 << 20, 120)
    assert use.line("ДИСК").endswith("💾 ДИСК: записано на диск — движок 6,0 МБ (записей: 300), программа 1,0 МБ (записей: 20)")
    now[5] = (7 << 20, 310)
    assert "движок 1,0 МБ (записей: 10), программа 0,0 МБ (записей: 0)" in use.line("ДИСК")
    now[5] = None
    assert "движок" not in use.line("ДИСК")
    now[9] = None
    assert use.line("ДИСК") == ""


def test_the_system_answers_for_this_process_and_not_for_a_missing_one():
    assert written(os.getpid()) is not None and written(2**22 + 11) is None
