"""Значок в трее не держит окно: с проводником Windows говорит отдельный поток (platforms.windows.tray_shell)."""

from __future__ import annotations

import ast
import threading
import time
from pathlib import Path

import pytest

from platforms.windows import tray_shell


class Explorer:
    """codes: ответы на просьбу добавить значок (0 — принял), дальше всегда последний."""

    def __init__(self, *codes: int) -> None:
        self.codes, self.calls, self.busy = list(codes) or [0], [], threading.Event()
        self.busy.set()

    def add(self, data) -> int:
        self.busy.wait(5)
        self.calls.append(("add", data))
        return self.codes.pop(0) if len(self.codes) > 1 else self.codes[0]

    def change(self, data) -> None:
        self.busy.wait(5)
        self.calls.append(("change", data))

    def remove(self, data) -> None:
        self.busy.wait(5)
        self.calls.append(("remove", data))


@pytest.fixture
def make(monkeypatch):
    lines, made = [], []
    monkeypatch.setattr(tray_shell, "log", lambda text, level="INFO": lines.append((level, text)))
    monkeypatch.setattr(tray_shell, "QUICK_PAUSE_S", 0.001)
    monkeypatch.setattr(tray_shell, "SLOW_PAUSE_S", 0.002)

    def build(*codes):
        explorer = Explorer(*codes)
        shell = tray_shell.TrayShell(explorer.add, explorer.change, explorer.remove, lambda data: f"панель задач зависла, значок {data}")
        made.append(shell)
        return explorer, shell, lines

    yield build
    for shell in made:
        shell.stop()


def _until(ready) -> None:
    deadline = time.monotonic() + 5
    while not ready():
        assert time.monotonic() < deadline
        time.sleep(0.002)


def test_the_window_does_not_wait_for_a_busy_explorer(make):
    explorer, shell, _lines = make()
    explorer.busy.clear()
    began = time.monotonic()
    shell.add(lambda: "icon")
    for number in range(50):
        shell.change(number)
    shell.balloon("hello")
    assert not shell.remove("bye", wait_s=0.05)
    assert time.monotonic() - began < 1
    explorer.busy.set()
    _until(lambda: ("remove", "bye") in explorer.calls)
    assert explorer.calls == [("add", "icon"), ("change", 49), ("change", "hello"), ("remove", "bye")]


def test_the_icon_comes_when_explorer_wakes_up_with_the_newest_picture(make):
    explorer, shell, lines = make(1460, 1460, 0)
    pictures = iter(("old", "newer", "newest"))
    shell.add(lambda: next(pictures))
    _until(lambda: lines)
    shell.change("green")
    _until(lambda: ("change", "green") in explorer.calls)
    assert [data for call, data in explorer.calls if call == "add"] == ["old", "newer", "newest"]
    assert lines == [("INFO", "Значок в трее появился с попытки 3, через 0 с")]


def test_a_long_refusal_is_told_once_with_the_reason_and_the_tries_go_on(make):
    explorer, shell, lines = make(1460)
    shell.add(lambda: "icon")
    _until(lambda: len(explorer.calls) > tray_shell.QUICK_TRIES + 5)
    assert len(lines) == 1 and lines[0][0] == "WARNING"
    assert "кодом 1460" in lines[0][1] and "панель задач зависла, значок icon" in lines[0][1]


def test_nothing_is_added_after_the_icon_was_removed_or_its_window_closed(make):
    explorer, shell, _lines = make(5)
    shell.add(lambda: "icon")
    _until(lambda: explorer.calls)
    assert shell.remove("bye", wait_s=5)
    count = len(explorer.calls)
    time.sleep(0.03)
    assert len(explorer.calls) == count and ("remove", "bye") not in explorer.calls  # его и не было
    shell.add(lambda: None)
    assert shell.remove("bye", wait_s=5) and len(explorer.calls) == count


def test_after_the_end_nobody_waits(make):
    _explorer, shell, _lines = make()
    shell.stop()
    assert shell.remove("bye", wait_s=5)


def test_only_the_thread_of_the_icon_calls_explorer():
    """Shell_NotifyIcon в потоке окна вешал окно, пока проводник Windows занят (около 45 человек в отчётах)."""
    path = Path(tray_shell.__file__).with_name("tray.py")
    callers = set()
    for function in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(function, ast.FunctionDef):
            callers |= {function.name for node in ast.walk(function)
                        if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "Shell_NotifyIconW"}
    assert callers == {"_put_icon", "_change_icon", "_remove_icon", "_plain_picture_words"}
    users = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") in callers:
            users.add(node.func.id)
    # её зовёт _panel_words, а ту TrayShell спрашивает из потока значка
    assert users == {"_plain_picture_words"}, "остальные функции только отдаются в TrayShell"
    assert "_panel_words(" not in path.read_text(encoding="utf-8").replace("def _panel_words(", "")
