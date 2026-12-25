"""The real program that opens every page of its window by itself (run by test_e2e_every_page.py, not by pytest)."""

from __future__ import annotations

import json
import os
import runpy
import sys
import threading
import time
import traceback
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "src"
PAUSE_S = float(os.environ.get("PAGE_WALK_PAUSE", "0.7"))  # the workers of a page read the disk after it is shown
RESULT = Path(os.environ["PAGE_WALK_RESULT"])
report: dict = {"shown": {}, "refused": {}, "crashes": []}


def _note_crash(kind, value, trace) -> None:
    report["crashes"].append("".join(traceback.format_exception(kind, value, trace))[-3000:])


_door: list = []


def _in_window(action):
    from PyQt6.QtCore import QObject, Qt, pyqtSignal, pyqtSlot
    from PyQt6.QtWidgets import QApplication

    if not _door:
        class Door(QObject):
            asked = pyqtSignal(object)

            @pyqtSlot(object)
            def open(self, job) -> None:
                job()

        door = Door()
        door.moveToThread(QApplication.instance().thread())
        door.asked.connect(door.open, Qt.ConnectionType.QueuedConnection)
        _door.append(door)
    box: dict = {}
    done = threading.Event()

    def _run() -> None:
        try:
            box["value"] = action()
        except Exception:
            _note_crash(*sys.exc_info())
        finally:
            done.set()

    _door[0].asked.emit(_run)
    if not done.wait(30):
        report["crashes"].append("the window did not answer for 30 s")
        raise SystemExit
    return box.get("value")


def _window():
    from PyQt6.QtWidgets import QApplication

    from ui.window_ui_session import get_window_ui_session

    for widget in QApplication.topLevelWidgets():
        if get_window_ui_session(widget) is not None:
            return widget
    return None


def _walk() -> None:
    while "PyQt6.QtWidgets" not in sys.modules or sys.modules["PyQt6.QtWidgets"].QApplication.instance() is None:
        time.sleep(0.1)
    window = None
    while window is None:
        time.sleep(0.5)
        window = _in_window(_window)
    time.sleep(3)  # the first pages of the program are still being built
    sys.excepthook = _note_crash  # the program sets its own one at start

    from app.page_names import PageName
    from settings.dpi.launch_method import get_current_launch_method
    from settings.mode import ALL_LAUNCH_METHODS
    from ui.navigation.schema import is_page_allowed_for_method
    from ui.window_adapter import get_current_page, get_loaded_page, show_page

    client = [sys.executable, str(SOURCE / "main.py"), "--cli"]
    import subprocess

    # a test program must not send its journals to the real server of the reports
    subprocess.run([*client, "reports", "auto", "off"], check=True, capture_output=True)
    for method in sorted(ALL_LAUNCH_METHODS):
        if subprocess.run([*client, "mode", "set", method.removesuffix("_mode")], capture_output=True).returncode:
            continue  # this system does not have the mode
        time.sleep(1.5)
        assert get_current_launch_method(default="") == method
        for name in PageName:
            if not is_page_allowed_for_method(name, method):
                continue
            _in_window(lambda name=name: show_page(window, name, allow_internal=True))
            time.sleep(PAUSE_S)
            opened = _in_window(lambda name=name: get_loaded_page(window, name) is not None and get_current_page(window) is get_loaded_page(window, name))
            report["shown" if opened else "refused"].setdefault(method, []).append(name.name)


def _main() -> None:
    try:
        _walk()
        report["finished"] = True
    except BaseException:
        _note_crash(*sys.exc_info())
    finally:
        RESULT.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    threading.Thread(target=_main, daemon=True, name="page-walk").start()
    sys.argv = [str(SOURCE / "main.py")]
    runpy.run_path(str(SOURCE / "main.py"), run_name="__main__")
