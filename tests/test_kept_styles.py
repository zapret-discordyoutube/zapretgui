"""Стиль меню не исчезает раньше самого меню: на этом программа падала в чистом Qt (ui.kept_styles)."""

from __future__ import annotations

import ast
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"

PROGRAM = """
import gc, sys
from PyQt6.QtWidgets import QApplication, QVBoxLayout, QWidget
app = QApplication([])
from qfluentwidgets import Action, DropDownPushButton, PushButton, RoundMenu
from qfluentwidgets.common import style_sheet
if "kept" in sys.argv:
    from ui.kept_styles import keep_library_styles
    keep_library_styles()
window = QWidget()
button = DropDownPushButton("x", window)
QVBoxLayout(window).addWidget(button)
window.show()
app.processEvents()

def new_menu():
    menu, old = RoundMenu(parent=button), button.menu()
    menu.addAction(Action("one", parent=menu))
    button.setMenu(menu)
    return old

def new_widget():  # what updateDynamicStyle does on Windows
    widget, old = PushButton("y", window), getattr(window, "inner", None)
    widget.setStyle(style_sheet.QStyleFactory.create("fusion"))
    widget.itself = widget
    widget.show()
    window.inner = widget
    return old

for step in range(30):
    old = {"menu": new_menu, "widget": new_widget}[sys.argv[1]]()
    if old is not None:
        old.deleteLater()
    del old
    gc.collect()  # the Python half goes before the widget of Qt
    window.resize(300 + step, 200)
    window.grab()
    if step % 3 == 2:
        app.processEvents()
print("alive")
"""


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-c", PROGRAM, *args], capture_output=True, text=True, timeout=60,
                          env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": str(SRC)})


@pytest.mark.parametrize("what", ["menu", "widget"])
def test_a_replaced_widget_does_not_break_the_program(what):
    done = _run(what, "kept")
    assert "alive" in done.stdout and done.returncode == 0, done.stderr[-1500:]  # the exit is clean too


def test_the_program_keeps_the_styles_before_the_window():
    text = (SRC / "main" / "qt_runtime.py").read_text(encoding="utf-8")
    assert "keep_library_styles()" in text


def test_the_library_makes_its_styles_only_where_we_keep_them():
    """После обновления библиотеки новое место с собственным стилем должно быть замечено здесь, а не падением у людей."""
    root = Path(importlib.util.find_spec("qfluentwidgets").origin).parent
    own = set()
    for path in root.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "setStyle" and node.args:
                made = ast.unparse(node.args[0])
                if made != "QApplication.style()":
                    own.add((path.relative_to(root).as_posix(), made))
    assert own == {
        ("common/style_sheet.py", "QStyleFactory.create('windowsvista')"),
        ("components/widgets/menu.py", "QStyleFactory.create('fusion')"),
        ("components/widgets/menu.py", "CustomMenuStyle()"),  # DWMMenu: the program has none, see the next test
    }


def test_the_program_has_no_widget_with_a_style_of_its_own():
    for path in SRC.rglob("*.py"):
        if path.name == "kept_styles.py":
            continue
        text = path.read_text(encoding="utf-8")
        assert not any(name in text for name in ("DWMMenu", "CustomMenuStyle", "HollowHandleStyle", "QStyleFactory")), path
