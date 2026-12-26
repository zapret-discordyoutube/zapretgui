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


def test_a_quiet_computer_is_free_after_several_calm_looks():
    ask = _gauge(*((100 + i, 10, 5, 40) for i in range(6)))
    assert [ask() for _ in range(6)] == [True, True, True, False, False, False]


def test_a_quiet_second_between_two_bursts_is_not_a_free_computer():
    ask = _gauge((100, 0, 0, 40), (101, 95, 5, 40), (102, 10, 5, 40), (103, 95, 5, 40), (104, 10, 5, 40), (105, 10, 5, 40),
                 (106, 10, 5, 40))
    assert [ask() for _ in range(7)] == [True] * 6 + [False]


def test_a_busy_disk_processor_or_full_memory_start_the_wait_again():
    for busy in ((104, 10, 90, 40), (104, 95, 5, 40), (104, 5, 5, 92)):
        ask = _gauge(*((100 + i, 5, 5, 40) for i in range(4)), busy, *((105 + i, 5, 5, 40) for i in range(3)))
        assert [ask() for _ in range(8)] == [True, True, True, False, True, True, True, False]


def test_an_old_look_tells_nothing_about_now():
    ask = _gauge(*((100 + i, 1, 1, 40) for i in range(4)), *((400 + i, 1, 1, 40) for i in range(4)))
    assert [ask() for _ in range(8)] == [True, True, True, False, True, True, True, False]


def test_a_system_without_counters_builds_as_before():
    assert ComputerPressure(read=lambda: Reading(1.0))() is False
