"""Сборка страниц про запас ждёт, пока компьютер занят другими программами (main.computer_pressure)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from log.pause_facts import Reading  # noqa: E402
from main.computer_pressure import ComputerPressure  # noqa: E402


def _gauge(*steps):
    """steps: (секунда, занято процессора %, занято диска %, памяти %) — счётчики между шагами набегают сами."""
    readings, idle, disk_idle, last = [], 0.0, 0.0, 0.0
    for at, cpu, disk, memory in steps:
        span, last = at - last, at
        idle += span * (1 - cpu / 100)
        disk_idle += span * (1 - disk / 100)
        readings.append((at, Reading(0.0, idle, at, memory, 0, at, disk_idle, 0, 0.0, 0, 0.0, 0)))
    moment = iter(readings)
    current = {}

    def step():
        current["at"], current["reading"] = next(moment)

    gauge = ComputerPressure(read=lambda: current["reading"], clock=lambda: current["at"])

    def ask():
        step()
        return gauge()

    return ask


def test_a_quiet_computer_is_free_from_the_second_look():
    ask = _gauge((100, 0, 0, 40), (101, 10, 5, 40), (102, 10, 5, 40))
    assert [ask(), ask(), ask()] == [True, False, False]


def test_a_busy_disk_processor_or_full_memory_make_it_wait():
    ask = _gauge((100, 0, 0, 40), (101, 10, 90, 40), (102, 95, 5, 40), (103, 5, 5, 92), (104, 5, 5, 40))
    assert [ask() for _ in range(5)] == [True, True, True, True, False]


def test_an_old_look_tells_nothing_about_now():
    ask = _gauge((100, 0, 0, 40), (400, 1, 1, 40), (401, 1, 1, 40))
    assert [ask(), ask(), ask()] == [True, True, False]


def test_a_system_without_counters_builds_as_before():
    assert ComputerPressure(read=lambda: Reading(1.0))() is False
