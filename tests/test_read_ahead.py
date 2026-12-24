"""Файлы программы читаются с диска заранее (platforms.windows.read_ahead)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from platforms.windows import read_ahead  # noqa: E402
from platforms.windows.launch import WindowsLaunch  # noqa: E402


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def _reader(loaded, asked, clock, answer=True):
    def prefetch(start, size):
        asked.append((clock.now, start, size))
        clock.now += 0.01
        return answer

    return read_ahead.ReadAhead(lambda: [(start, size) for at, start, size in loaded if at <= clock.now], prefetch, clock, clock.sleep)


def test_every_file_is_asked_once_and_soon_after_it_is_loaded():
    clock, asked = _Clock(), []
    loaded = [(0.0, 0x1000, 93 << 20), (0.4, 0x2000, 5 << 20), (6.0, 0x3000, 1 << 20)]
    reader = _reader(loaded, asked, clock)
    reader.run()
    assert [start for _at, start, _size in asked] == [0x1000, 0x2000, 0x3000]
    assert all(when - at <= 0.2 for (when, _s, _n), (at, _s2, _n2) in zip(asked, loaded))
    assert reader.files == 3 and reader.total_bytes == 99 << 20 and round(reader.spent_s, 2) == 0.03


def test_it_ends_when_nothing_is_loaded_any_more():
    clock, asked = _Clock(), []
    _reader([(0.0, 0x1000, 10)], asked, clock).run()
    assert read_ahead.QUIET_S <= clock.now < read_ahead.QUIET_S + 1

    clock, asked = _Clock(), []  # файлы идут без конца: предел всё равно есть
    _reader([(at / 2, at + 1, 10) for at in range(1000)], asked, clock).run()
    assert clock.now < read_ahead.LONGEST_S + 1


def test_a_refusal_is_counted_and_not_repeated():
    clock, asked = _Clock(), []
    reader = _reader([(0.0, 0x1000, 10)], asked, clock, answer=False)
    reader.run()
    assert len(asked) == 1 and reader.files == 0 and reader.refused == 1


def test_no_reading_when_memory_is_short(monkeypatch):
    from platforms.windows import working_set

    monkeypatch.setattr(read_ahead, "_windows_calls", lambda: (lambda: [], lambda start, size: True))
    monkeypatch.setattr(read_ahead.ReadAhead, "run", lambda self: started.append(1))
    monkeypatch.setattr(read_ahead, "_report", lambda reader: None)
    for free, expected in ((300 << 20, 0), (4 << 30, 1), (None, 1)):
        started = []
        monkeypatch.setattr(working_set, "available_physical_bytes", lambda free=free: free)
        read_ahead._work()
        assert len(started) == expected


def test_the_program_starts_it_before_anything_else(monkeypatch):
    calls = []
    monkeypatch.setattr(read_ahead, "start_read_ahead", lambda: calls.append(1))
    WindowsLaunch().prepare_process()
    assert calls == [1]
    gate = (Path(__file__).resolve().parents[1] / "src" / "main" / "launch_gate.py").read_text(encoding="utf-8")
    body = gate.split("def pass_launch_gate", 1)[1]
    assert body.index("prepare_process()") < body.index("_check_launch()")


def test_both_spellings_of_the_program_folder_are_ours():
    # win10 2026-12-24, 22.0.1.96: Zapret.exe стоял в «_internal», а Qt для Python — в «_INTER~1»: 127 МБ из 151 пропущены
    def own(name: str) -> bool:
        return read_ahead.is_own_file(name, "c:\\program files\\zapret\\_internal\\", lambda path: path.replace(
            "PROGRA~1", "Program Files").replace("_INTER~1", "_internal"))

    assert own("C:\\Program Files\\Zapret\\_internal\\Zapret.exe")
    assert own("C:\\PROGRA~1\\Zapret\\_INTER~1\\libcrypto-3.dll")
    assert own("C:\\Program Files\\Zapret\\_INTER~1\\PyQt6\\QtCore.pyd")
    assert not own("C:\\Windows\\System32\\ntdll.dll")
    assert not own("C:\\PROGRA~1\\Other\\x.dll")
