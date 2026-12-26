"""Кнопка «развернуть» работает и тогда, когда Windows не принимает команду библиотеки рамки (отчёт 22.0.1.126, код 1400)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from main.qt_runtime import _maximize_through_qt_when_windows_refuses


class Window:
    def __init__(self, maximized: bool) -> None:
        self.maximized, self.calls = maximized, []

    def isMaximized(self) -> bool:
        return self.maximized

    def showMaximized(self) -> None:
        self.calls.append("maximize")

    def showNormal(self) -> None:
        self.calls.append("restore")

    def winId(self) -> int:
        return 5

    def windowHandle(self):
        return SimpleNamespace(winId=lambda: 6)


def _library(refuse: bool):
    sent = []

    class WindowsMoveResize:
        @classmethod
        def toggleMaxState(cls, window) -> None:
            sent.append(window)
            if refuse:
                raise OSError(1400, "PostMessage", "Недопустимый дескриптор окна.")

    return SimpleNamespace(WindowsMoveResize=WindowsMoveResize), sent


@pytest.mark.parametrize("maximized, call", [(False, "maximize"), (True, "restore")])
def test_qt_does_it_when_windows_refuses(maximized, call, monkeypatch):
    lines = []
    monkeypatch.setattr("log.log.log", lambda text, level="INFO": lines.append((level, text)))
    library, _sent = _library(refuse=True)
    _maximize_through_qt_when_windows_refuses(library)
    window = Window(maximized)
    library.WindowsMoveResize.toggleMaxState(window)
    library.WindowsMoveResize.toggleMaxState(window)
    assert window.calls == [call, call]
    assert len(lines) == 1 and lines[0][0] == "INFO" and "у программы 5, у Qt 6" in lines[0][1]


def test_the_library_does_it_as_before_when_windows_accepts():
    library, sent = _library(refuse=False)
    _maximize_through_qt_when_windows_refuses(library)
    window = Window(False)
    library.WindowsMoveResize.toggleMaxState(window)
    assert sent == [window] and window.calls == []


def test_the_installed_library_still_has_the_place_we_replace():
    """Имя класса и метода взяты из библиотеки: после её обновления замена не должна молча перестать работать."""
    import ast
    import importlib.util
    from pathlib import Path

    root = Path(importlib.util.find_spec("qframelesswindow").origin).parent
    tree = ast.parse((root / "utils" / "win32_utils.py").read_text(encoding="utf-8"))
    methods = {item.name for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "WindowsMoveResize"
               for item in node.body if isinstance(item, ast.FunctionDef)}
    assert "toggleMaxState" in methods
    assert "MoveResize.toggleMaxState(window)" in (root / "utils" / "__init__.py").read_text(encoding="utf-8")
