"""Рамка окна не ждёт проводник Windows (platforms.windows.taskbar_answers)."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from platforms.windows import taskbar_answers


class Taskbar:
    BOTTOM, NO_POSITION = 3, 4
    hides, busy, asked = False, None, []

    @staticmethod
    def isAutoHide():
        Taskbar.busy.wait(5)
        return Taskbar.hides

    @classmethod
    def getPosition(cls, window):
        cls.asked.append(window)
        return cls.BOTTOM


@pytest.fixture
def library(monkeypatch):
    """Свежая библиотека рамки; redone — окна, у которых Windows попросили пересчитать рамку."""
    kind = type("Taskbar", (Taskbar,), {})
    Taskbar.hides, Taskbar.busy, Taskbar.asked = False, threading.Event(), []
    redone, lines = [], []
    monkeypatch.setattr(taskbar_answers, "_redo_frame", redone.append)
    monkeypatch.setattr(taskbar_answers, "log", lambda text, level="INFO": lines.append(text))
    monkeypatch.setattr(taskbar_answers, "FRESH_S", 0.0)
    yield SimpleNamespace(utils=SimpleNamespace(Taskbar=kind), taskbar=kind, redone=redone, lines=lines)
    Taskbar.busy.set()


def _until(ready) -> None:
    deadline = time.monotonic() + 5
    while not ready():
        assert time.monotonic() < deadline
        time.sleep(0.002)


def test_the_window_does_not_wait_and_gets_its_strip_later(library, monkeypatch):
    monkeypatch.setattr(taskbar_answers, "LONG_WAIT_S", 0.0)
    Taskbar.hides = True
    answers = taskbar_answers.answer_for_taskbar(library.utils)
    answers.note_window(77)
    began = time.monotonic()
    assert library.taskbar.isAutoHide() is False and library.taskbar.getPosition(77) == Taskbar.NO_POSITION
    assert time.monotonic() - began < 1
    Taskbar.busy.set()
    _until(lambda: library.redone)
    assert library.taskbar.isAutoHide() is True and library.taskbar.getPosition(77) == Taskbar.BOTTOM
    assert library.redone == [77] and Taskbar.asked[0] == 77
    assert len(library.lines) == 1 and "окно его не ждало" in library.lines[0]


def test_an_answer_that_did_not_change_touches_nothing(library):
    Taskbar.busy.set()
    answers = taskbar_answers.answer_for_taskbar(library.utils)
    answers.note_window(77)
    for _ in range(20):
        assert library.taskbar.isAutoHide() is False
        time.sleep(0.002)
    assert not library.redone and not Taskbar.asked and not library.lines


def test_a_taskbar_that_starts_to_hide_is_noticed(library):
    Taskbar.busy.set()
    taskbar_answers.answer_for_taskbar(library.utils).note_window(77)
    Taskbar.hides = True
    _until(lambda: library.taskbar.isAutoHide())
    assert library.redone == [77]


def test_a_library_of_another_make_is_left_alone():
    assert taskbar_answers.answer_for_taskbar(SimpleNamespace()) is None


def test_the_library_still_asks_in_the_way_we_answer():
    """Обновление qframelesswindow не должно молча вернуть вопрос в поток окна."""
    from importlib.util import find_spec
    from pathlib import Path

    folder = Path(find_spec("qframelesswindow").origin).parent
    window = (folder / "windows" / "__init__.py").read_text(encoding="utf-8")
    utils = (folder / "utils" / "win32_utils.py").read_text(encoding="utf-8")
    assert "Taskbar.isAutoHide()" in window and "Taskbar.getPosition(msg.hWnd)" in window
    assert "SHAppBarMessage" not in window and "def isAutoHide():" in utils and "NO_POSITION = 4" in utils
