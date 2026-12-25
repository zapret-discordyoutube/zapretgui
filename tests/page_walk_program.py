"""The real program that opens every page of its window by itself, or presses its buttons (run by the e2e tests, not by pytest)."""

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


# (mode, page, the attribute of the page, the command its press must give)
PRESSES = (
    ("zapret2_mode", "ZAPRET2_MODE_CONTROL", "discord_restart_toggle", "settings set"),
    ("zapret2_mode", "ZAPRET2_MODE_CONTROL", "auto_dpi_toggle", "settings set"),
    ("zapret2_mode", "ZAPRET2_MODE_CONTROL", "wssize_toggle", "profile edit set-wssize-enabled"),
    ("zapret2_mode", "ZAPRET2_MODE_CONTROL", "debug_log_toggle", "profile edit set-debug-log-enabled"),
    ("zapret2_mode", "APPEARANCE", "_live_animations_switch", "look set"),
    ("zapret2_mode", "SERVERS", "update_card", "update check"),
    ("zapret2_mode", "TELEGRAM_PROXY", "_btn_toggle", "telegram st"),  # start or stop: it may have started with the program
    ("zapret2_mode", "BLOCKCHECK", "_start_btn", "check run"),
    ("zapret2_mode", "BLOCKCHECK", "_stop_btn", "check stop"),
    ("orchestra", "ORCHESTRA_SETTINGS", "discord_restart_toggle", "settings set"),
    ("orchestra", "ORCHESTRA_SETTINGS", "debug_switch", "orchestra debug"),
    ("orchestra", "ORCHESTRA_SETTINGS", "save_rules_btn", "orchestra rules"),
)
WINDOW_COMMAND = "Команда (окно) «"


def _journal() -> str:
    from log.log import LOG_FILE

    return Path(LOG_FILE).read_text(encoding="utf-8", errors="replace")


def _click(widget) -> str:
    """A real click of the mouse on what a person sees; returns why it was impossible."""
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest

    for inner in ("_switch_button", "indicator", "check_button"):
        widget = getattr(widget, inner, widget)
    if not widget.isEnabled() or not widget.isVisible():
        return f"enabled={widget.isEnabled()} visible={widget.isVisible()}"
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton)
    return ""


def _press_buttons(window, client) -> None:
    import subprocess

    from app.page_names import PageName
    from ui.window_adapter import get_loaded_page, show_page

    report["pressed"], report["silent"] = [], []
    mode = ""
    for method, page_name, attribute, command in PRESSES:
        if method != mode:
            there = subprocess.run([*client, "mode", "set", method.removesuffix("_mode")], capture_output=True).returncode == 0
            mode = method
            time.sleep(1.5)
        if not there:
            continue  # this system does not have the mode (Linux: only Zapret 2)
        name = PageName[page_name]
        _in_window(lambda name=name: show_page(window, name, allow_internal=True))
        why = "the page has no such button"
        until = time.monotonic() + 8  # the lower blocks of a page are built after it is shown
        while time.monotonic() < until:
            time.sleep(0.3)
            widget = _in_window(lambda name=name, attribute=attribute: getattr(get_loaded_page(window, name), attribute, None))
            if widget is None:
                continue
            before = _journal().count(WINDOW_COMMAND + command)
            why = _in_window(lambda widget=widget: _click(widget))
            if not why:
                break
        heard = False
        until = time.monotonic() + 8
        while not why and not heard and time.monotonic() < until:
            time.sleep(0.2)
            heard = _journal().count(WINDOW_COMMAND + command) > before
        report["pressed" if heard else "silent"].append(f"{page_name}.{attribute}: {command}" + ("" if heard else f" ({why or 'no command in the journal'})"))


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
    if os.environ.get("PAGE_WALK_PRESS"):
        _press_buttons(window, client)
        return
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
