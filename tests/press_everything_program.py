"""The real program that presses every control of its window by itself (run by test_e2e_every_control.py, not by pytest).

What a press must lead to is a command. The commands that change something are not carried out here: they are written down and
answered with a refusal, so nothing is installed, sent or switched off. Beside them two more things are watched:
- what the press has changed on the screen (another page, a dialog, a menu, the look of the page): that is all a control without
  a command may do;
- the system calls of the whole program (sys.addaudithook): a file written, a process started, a connection opened by the code of
  the window outside a command.
"""

from __future__ import annotations

import json
import os
import re
import runpy
import sys
import threading
import time
from pathlib import Path

import page_walk_program as walk

SOURCE = walk.SOURCE
OUT = Path(os.environ["PRESS_RESULT"])
ONLY = os.environ.get("PRESS_ONLY", "")  # names of pages, for a quick look at a few of them
SAMPLE = Path(os.environ["PRESS_SAMPLE"])  # what a file dialog "chooses"
DEPTH = 2  # a control, then what it has opened, then what that has opened
report: dict = {"controls": [], "own_hands": [], "crashes": walk.report["crashes"], "pages": []}
heard: list[tuple[float, str, bool]] = []  # (when, command, does it change something)
pressing = threading.Event()
REFUSAL = "проба нажатий: команда записана, но не выполнена"
SHARD, SHARDS = (int(part) for part in os.environ.get("PRESS_SHARD", "0/1").split("/"))  # several programs share the pages


# ---- the ears: commands and system calls


def _listen_to_commands() -> None:
    from cli.catalog import find
    from cli.dispatcher import Dispatcher
    from cli.model import CommandOutcome

    real = Dispatcher.dispatch

    def dispatch(self, args, *, from_window=False, attachment=None):
        if not from_window:
            return real(self, args, from_window=False, attachment=attachment)
        command, _rest = find([str(arg) for arg in args if not str(arg).startswith("--")])
        name, changes = (command.name, command.changes) if command else ("?" + " ".join(map(str, args))[:60], True)
        heard.append((time.monotonic(), name, changes))
        if changes and pressing.is_set():
            return CommandOutcome(name=name, code=1, text=REFUSAL, data={"busy": True})  # a page that waits for a check stops waiting
        return real(self, args, from_window=True, attachment=attachment)

    Dispatcher.dispatch = dispatch


_WATCHED = {
    "subprocess.Popen", "os.system", "os.remove", "os.rename", "os.rmdir", "os.mkdir", "shutil.rmtree", "shutil.copyfile", "shutil.move",
    "socket.connect", "socket.sendto", "webbrowser.open", "os.startfile", "winreg.SetValue", "winreg.CreateKey", "winreg.DeleteKey", "winreg.DeleteValue",
}


def _listen_to_the_system() -> None:
    from app.architecture_checks import _is_window_file

    root = str(SOURCE) + os.sep
    kinds: dict[str, str] = {}

    def kind_of(name: str) -> str:
        found = kinds.get(name)
        if found is None:
            rel = name[len(root):].replace(os.sep, "/") if name.startswith(root) else ""
            found = "command" if rel == "cli/dispatcher.py" else "window" if rel and _is_window_file("src/" + rel) else ""
            kinds[name] = found
        return found

    def hook(event: str, args) -> None:
        if not pressing.is_set():
            return
        if event == "os.mkdir" and os.path.isdir(args[0]):
            return  # reading a folder that must exist: nothing is made
        if event == "open":
            mode, flags = args[1], args[2]
            writes = any(sign in mode for sign in "wax+") if isinstance(mode, str) else bool((flags or 0) & (os.O_WRONLY | os.O_RDWR))
            if not writes:
                return
        elif event not in _WATCHED:
            return
        frame, place = sys._getframe(1), ""
        while frame is not None:
            kind = kind_of(frame.f_code.co_filename)
            if kind == "command":
                return
            if kind == "window" and not place:
                place = f"{frame.f_code.co_filename[len(root):]}:{frame.f_lineno} {frame.f_code.co_name}"
            frame = frame.f_back
        if place:
            report["own_hands"].append(f"{event} {str(args[:1])[:120]} <- {place}")

    sys.addaudithook(hook)


def _answer_file_dialogs() -> None:
    """A system dialog would wait for a person for ever."""
    from PyQt6.QtWidgets import QFileDialog

    QFileDialog.getOpenFileName = staticmethod(lambda *_a, **_k: (str(SAMPLE), ""))
    QFileDialog.getOpenFileNames = staticmethod(lambda *_a, **_k: ([str(SAMPLE)], ""))
    QFileDialog.getSaveFileName = staticmethod(lambda *_a, **_k: (str(SAMPLE.with_name("saved.txt")), ""))
    QFileDialog.getExistingDirectory = staticmethod(lambda *_a, **_k: str(SAMPLE.parent))


def _note_crash(kind, value, trace) -> None:
    if REFUSAL not in str(value):  # our own answer to the button, not a mistake of the program
        walk._note_crash(kind, value, trace)


# ---- the hands


_STATE = re.compile(r"(?:, (?:не )?(?:выбран[оа]?|включен[оа]|выключен[оа]|доступно|недоступно|нажата|текущ|вариантов|развёрнут|свёрнут|строки|пусто).*|: (?:строки|пусто|включен|выключен|выбран).*)$", re.IGNORECASE)


def _name(widget, root, label: str) -> str:
    """A name that stays the same whatever the control is set to: the field of the page that holds it (or the block it stands in),
    and its words without the state."""
    held, part = "", widget
    while part is not None and part is not root:
        owner = part.parentWidget()
        for holder in (owner, root):
            key = next((key for key, value in getattr(holder, "__dict__", {}).items() if value is part and not key.startswith("__")), "")
            if key.strip("_") not in ("", "content", "switch_button", "button", "combo", "view", "container"):
                held = key.strip("_") if holder is root else f"{type(holder).__name__}.{key.strip('_')}"
                break
        if held and (part is widget or "." not in held):
            break
        part = owner
    if held and part is widget:
        return held
    label = re.sub(r"\d+", "#", _STATE.sub("", label))
    return " ".join(word for word in (held, f"«{label}»" if label else "") if word) or type(widget).__name__


def _words(widget) -> str:
    for name in ("accessibleName", "text", "title", "toolTip", "placeholderText"):
        value = getattr(widget, name, None)
        try:
            value = value() if callable(value) else value
        except Exception:
            continue
        value = " ".join(str(value or "").split())
        if value and "<" not in value:
            return value[:60]
    return ""


def _own_label(widget) -> str:
    """The words of the control or of the row it stands in: a switch itself says only «Вкл.»."""
    from PyQt6.QtWidgets import QLabel

    words = _words(widget)
    if words and words not in {"Вкл.", "Выкл.", "On", "Off", "Вкл", "Выкл"} and not words.isdigit():
        return words
    parent = widget.parentWidget()
    for _ in range(3):
        if parent is None:
            break
        labels = [_words(label) for label in parent.findChildren(QLabel) if label.isVisible() and _words(label)]
        if labels:
            return labels[0]
        parent = parent.parentWidget()
    return words


_OWN_MOUSE: dict = {}


def _draws_its_own_buttons(kind: type) -> bool:
    """A widget of ours that answers the mouse by itself: tiles drawn on one canvas, the round button of the status card."""
    if kind not in _OWN_MOUSE:
        ours = [base for base in kind.__mro__ if str(getattr(sys.modules.get(base.__module__), "__file__", "")).startswith(str(SOURCE))]
        _OWN_MOUSE[kind] = any("mouseReleaseEvent" in vars(base) or "mousePressEvent" in vars(base) for base in ours) and not hasattr(kind, "clicked")
    return _OWN_MOUSE[kind]


def _controls(root) -> list:
    """What a person can press inside a widget, the outer control only: the switch, not the round of the switch."""
    from PyQt6.QtWidgets import QAbstractButton, QAbstractItemView, QAbstractSlider, QAbstractSpinBox, QLineEdit, QScrollBar, QWidget

    found, inside = [], set()
    for widget in [root, *root.findChildren(QWidget)]:
        if id(widget.parentWidget()) in inside:
            inside.add(id(widget))
            continue
        if not widget.isVisible() or isinstance(widget, QScrollBar) or type(widget).__name__ in {"ScrollBarHandle", "ArrowButton", "ScrollButton"}:
            continue
        kind = ""
        if isinstance(widget, QAbstractSpinBox):
            kind = "number"
        elif isinstance(widget, QAbstractSlider):
            kind = "slider"
        elif isinstance(widget, QLineEdit):
            kind = "field"
        elif hasattr(widget, "checkedChanged") and hasattr(widget, "setChecked"):
            kind = "switch"
        elif isinstance(widget, QAbstractButton):
            kind = "button"
        elif isinstance(widget, QAbstractItemView):
            kind = "list"
        elif widget is not root and _draws_its_own_buttons(type(widget)):
            kind = "area"
        elif hasattr(type(widget), "clicked") and widget is not root:
            # a card is a button only when somebody listens to it
            try:
                kind = "card" if widget.receivers(widget.clicked) > 0 else ""
            except Exception:
                kind = "card"
        if kind:
            found.append((kind, widget))
            if kind not in ("card", "area"):
                inside.add(id(widget))
    return found


def _inner(widget):
    for name in ("_switch_button", "switchButton"):
        widget = getattr(widget, name, None) or widget
    return getattr(widget, "indicator", None) or widget


def _parents(widget):
    while widget is not None:
        yield widget
        widget = widget.parentWidget()


def _press(kind: str, widget) -> None:
    from PyQt6.QtCore import QPoint, Qt
    from PyQt6.QtTest import QTest

    from PyQt6.QtWidgets import QDialog, QLineEdit

    left = Qt.MouseButton.LeftButton
    form = widget.window() if isinstance(widget.window(), QDialog) else next((p for p in _parents(widget) if isinstance(p, QDialog)), None)
    if form is not None and kind == "button":
        for field in form.findChildren(QLineEdit):  # an empty form gives no command
            if field.isVisible() and not field.text():
                field.setText("443")
    if kind == "switch":
        QTest.mouseClick(_inner(widget), left)
    elif kind == "number":
        widget.setFocus()
        before = widget.text()
        QTest.keyClick(widget, Qt.Key.Key_Up)
        if widget.text() == before:
            QTest.keyClick(widget, Qt.Key.Key_Down)
        QTest.keyClick(widget, Qt.Key.Key_Return)
    elif kind == "slider":
        widget.setFocus()
        step = Qt.Key.Key_Right if widget.value() < widget.maximum() else Qt.Key.Key_Left
        QTest.keyClick(widget, step)
        widget.sliderReleased.emit()
    elif kind == "field":
        widget.setFocus()
        QTest.keyClicks(widget, "1")
        QTest.keyClick(widget, Qt.Key.Key_Return)
        widget.clearFocus()
    elif kind == "area" or (kind == "card" and hasattr(widget, "button_rect")):
        # the first spots of a canvas and its middle: a tile, a mark on it, the round button
        width, height = widget.width(), widget.height()
        round_button = [widget.button_rect().center()] if hasattr(widget, "button_rect") else []
        for spot in (*round_button, QPoint(width // 2, height // 2), QPoint(min(60, width // 2), min(70, height // 2)), QPoint(min(60, width // 2), min(110, height - 2))):
            QTest.mouseMove(widget, spot)
            QTest.mouseClick(widget, left, pos=spot)
    elif kind in ("list", "list menu"):
        model = widget.model()
        rows = [model.index(row, 0) for row in range(min(model.rowCount(), 12))] if model is not None else []
        spots = [widget.visualRect(index).center() for index in rows if widget.visualRect(index).isValid()]
        spot = next((spot for spot in reversed(spots) if widget.viewport().rect().contains(spot)), QPoint(5, 5))
        if kind == "list menu":
            from PyQt6.QtGui import QContextMenuEvent
            from PyQt6.QtWidgets import QApplication

            QTest.mouseClick(widget.viewport(), Qt.MouseButton.RightButton, pos=spot)
            port = widget.viewport()
            QApplication.sendEvent(port, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, spot, port.mapToGlobal(spot)))
        else:
            QTest.mouseClick(widget.viewport(), left, pos=spot)
            QTest.mouseDClick(widget.viewport(), left, pos=spot)
    else:
        QTest.mouseClick(widget, left)


def _menus() -> list:
    from PyQt6.QtWidgets import QApplication

    return [w for w in QApplication.topLevelWidgets() if w.isVisible() and callable(getattr(w, "actions", None)) and w.windowType().name in {"Popup", "Tool"} and w.actions()]


def _dialogs(window) -> list:
    from PyQt6.QtWidgets import QDialog

    from PyQt6.QtWidgets import QApplication

    inner = [w for w in window.findChildren(QDialog) if w.isVisible()]
    return inner + [w for w in QApplication.topLevelWidgets() if isinstance(w, QDialog) and w.isVisible() and w not in inner]


def _close_everything(window) -> None:
    for menu in _menus():
        menu.close()
    for dialog in reversed(_dialogs(window)):
        dialog.reject()
    from PyQt6.QtWidgets import QApplication

    for widget in QApplication.topLevelWidgets():
        if widget is not window and widget.isVisible():
            widget.close()


def _look(window) -> int:
    """The screen as a number: what a person sees after the press."""
    from PyQt6.QtGui import QImage

    picture = window.grab().toImage().convertToFormat(QImage.Format.Format_RGB32)
    data = picture.constBits()
    data.setsize(picture.sizeInBytes())
    return hash(bytes(data))


class Presser:
    def __init__(self, window, page_name) -> None:
        self.window, self.page_name = window, page_name
        self.noise: set[str] = set()  # what the page asks by itself, with nobody near it
        self.known: set = set()
        self.alike: dict = {}

    def _page(self):
        from ui.window_adapter import get_loaded_page

        return get_loaded_page(self.window, self.page_name)

    def _home(self) -> None:
        from ui.window_adapter import get_current_page, show_page

        _close_everything(self.window)
        if get_current_page(self.window) is not self._page() or self._page() is None:
            show_page(self.window, self.page_name, allow_internal=True)

    def _seen(self):
        from ui.window_adapter import get_current_page

        page = get_current_page(self.window)
        return {
            "page": getattr(getattr(page, "_page_registry_name", None), "name", type(page).__name__),
            "dialogs": [type(d).__name__ for d in _dialogs(self.window)], "menus": len(_menus()), "look": _look(self.window),
        }

    def open(self) -> None:
        walk._in_window(self._home)
        time.sleep(1.2)
        start = len(heard)
        time.sleep(0.6)
        self.noise = {name for _at, name, _changes in heard[start:]}
        # the lower part of a long page and the lists read from the disk come later: look again until there is nothing new
        for _round in range(4):
            fresh = self._fresh([])
            for step in fresh:
                self._go([step], 1)
            if not fresh:
                break

    def _fresh(self, path: list) -> list:
        """The controls of the page nobody has pressed yet; the tabs go last, for they hide the others."""
        rows = []
        for kind, what in walk._in_window(lambda: (self._page() and self._listed(self._page())) or []):
            key = (kind, what["name"], what["number"])
            alike = (kind, what["type"], what["home"])
            if key in self.known:
                continue
            self.known.add(key)
            if what["loose"]:
                self.alike[alike] = self.alike.get(alike, 0) + 1
                if self.alike[alike] > 3:
                    continue  # the tiles of one list: three of them stand for all
            rows.append((kind, what))
        return sorted(rows, key=lambda row: bool(re.match(r"(Вкладк|Раздел)", row[1]["label"])))

    def _listed(self, root) -> list[tuple[str, dict]]:
        seen: dict = {}
        rows = []
        for kind, widget in _controls(root):
            label = _own_label(widget)
            base = (kind, type(widget).__name__, label)
            seen[base] = seen.get(base, 0) + 1
            if seen[base] > 2:
                continue  # thirty equal rows of a list are one control
            what = {
                "type": base[1], "label": label, "number": seen[base], "enabled": bool(widget.isEnabled() and _inner(widget).isEnabled()),
                "name": _name(widget, root, label), "ref": widget, "home": id(widget.parentWidget()),
                "loose": kind == "card" and _name(widget, root, label).startswith("«"), "choice": hasattr(widget, "currentIndex") and hasattr(widget, "addItem"),
            }
            rows.append((kind, what))
            if kind == "list":
                rows.append(("list menu", what))
        return rows

    def _find(self, root, kind: str, what: dict):
        from PyQt6 import sip

        # the same object, while it lives: the words of a control change with its state
        if what.get("ref") is not None and not sip.isdeleted(what["ref"]) and what["ref"].isVisible():
            return what["ref"]
        seen = 0
        wanted = "list" if kind == "list menu" else kind
        for found, widget in _controls(root):
            if found == wanted and type(widget).__name__ == what["type"] and _own_label(widget) == what["label"]:
                seen += 1
                if seen == what["number"]:
                    return widget
        return None

    @staticmethod
    def _shown(what: dict) -> bool:
        from PyQt6 import sip

        return what.get("ref") is not None and not sip.isdeleted(what["ref"]) and what["ref"].isVisible()

    def _go(self, path: list, depth: int) -> None:
        """Presses the last control of the path; the ones before it only open the way to it."""
        kind, what = path[-1]
        name = " > ".join(f"{k} {w['name']}" for k, w in path)
        row = {"page": self.page_name.name, "name": name, "commands": [], "effect": ""}
        if not what["enabled"]:
            row["effect"] = "disabled"
            report["controls"].append(row)
            return
        walk._in_window(self._home)
        there = len(path) > 1 and walk._in_window(lambda: self._shown(path[-1][1]))
        for index, (k, w) in enumerate(path):
            last = index == len(path) - 1
            if there and not last:
                continue  # it is on the screen already: a second press on an unfolding button would hide it
            time.sleep(0.03 if index == 0 else 0.35)
            before = walk._in_window(self._seen) if last else None
            start = len(heard)
            if not walk._in_window(lambda k=k, w=w, index=index: self._start(k, w, index)):
                row["effect"] = "lost"  # the control has gone: the way to it depends on what was pressed before
                report["controls"].append(row)
                return
        opened = None
        until = time.monotonic() + 3.0
        while time.monotonic() < until:
            time.sleep(0.06)
            row["commands"] = sorted({n for _at, n, changes in heard[start:] if changes or n not in self.noise})
            if row["commands"]:
                break
            opened = walk._in_window(self._seen)
            if opened["page"] != before["page"] or len(opened["dialogs"]) > len(before["dialogs"]) or opened["menus"] > before["menus"]:
                break
            if opened["look"] != before["look"] and time.monotonic() > until - 0.8:
                break
        if opened is None:
            opened = walk._in_window(self._seen)
        deeper = []
        if opened["menus"] > before["menus"]:
            row["effect"] = "menu"
            deeper = walk._in_window(lambda: [("menu item", {"label": a.text(), "name": "«" + re.sub(r"\d+", "#", _STATE.sub("", a.text())) + "»", "enabled": a.isEnabled()}) for a in _menus()[-1].actions() if a.text()])
            if what.get("choice"):  # a list of values: one value that is not chosen yet stands for all of them
                deeper = [("menu item", {**w, "name": "another value"}) for k, w in deeper if w["label"] not in what["label"] and w["enabled"]][:1]
        elif len(opened["dialogs"]) > len(before["dialogs"]):
            row["effect"] = "dialog " + opened["dialogs"][-1]
            deeper = walk._in_window(lambda: self._listed(_dialogs(self.window)[-1]) if _dialogs(self.window) else [])
        elif opened["page"] != before["page"]:
            row["effect"] = "page " + opened["page"]
        elif len(opened["dialogs"]) < len(before["dialogs"]):
            row["effect"] = "closes the dialog"
        elif opened["look"] != before["look"]:
            row["effect"] = "look"
        if row["effect"] == "look" and not row["commands"] and len(path) == 1 and kind in ("button", "card"):
            deeper = self._fresh(path)  # a tab or an unfolded card: what it has shown is pressed while it is there
        report["controls"].append(row)
        if depth <= DEPTH:
            for step in deeper[:14] if row["effect"] != "look" else deeper:
                self._go([*path, step], depth + 1)

    def _start(self, kind: str, what: dict, index: int) -> bool:
        """Finds the control and presses it a moment later: a dialog keeps its press waiting until it is closed."""
        from PyQt6.QtCore import QTimer

        if kind == "menu item":
            action = next((a for menu in reversed(_menus()) for a in menu.actions() if a.text() == what["label"]), None)
            if action is None:
                return False
            menu = _menus()[-1]
            QTimer.singleShot(0, lambda: (action.trigger(), menu.close()))
            return True
        root = self._page() if index == 0 else [self._page(), *_dialogs(self.window)][-1]  # a tab shows its controls on the page itself
        widget = self._find(root, kind, what) if root is not None else None
        if widget is None:
            return False
        QTimer.singleShot(0, lambda: _press(kind, widget))
        return True


def _shard_of(page: str) -> int:
    """A page opened from another one (the text of a preset, a profile) needs the choice made there: a family stays together."""
    families = (("ZAPRET2",), ("ZAPRET1", "APPEARANCE", "FAKES"), ("BLOCKCHECK", "NETWORK", "HOSTS", "ABOUT", "PREMIUM"))
    return next((index for index, starts in enumerate(families) if page.startswith(starts)), len(families)) % SHARDS


def _walk() -> None:
    import subprocess

    while "PyQt6.QtWidgets" not in sys.modules or sys.modules["PyQt6.QtWidgets"].QApplication.instance() is None:
        time.sleep(0.1)
    window = None
    while window is None:
        time.sleep(0.5)
        window = walk._in_window(walk._window)
    time.sleep(3)
    sys.excepthook = _note_crash
    walk._in_window(_answer_file_dialogs)
    _listen_to_commands()
    _listen_to_the_system()

    from app.page_names import PageName
    from settings.mode import ALL_LAUNCH_METHODS
    from ui.navigation.schema import is_page_allowed_for_method

    client = [sys.executable, str(SOURCE / "main.py"), "--cli"]
    subprocess.run([*client, "reports", "auto", "off"], check=True, capture_output=True)
    done: set = set()
    for method in ("zapret2_mode", *sorted(set(ALL_LAUNCH_METHODS) - {"zapret2_mode"}), "every other page"):
        # Linux has only Zapret 2: the pages of the other modes are opened all the same, they are the same code
        if subprocess.run([*client, "mode", "set", method.removesuffix("_mode")], capture_output=True).returncode and method != "every other page":
            continue
        time.sleep(1.5)
        # the look goes last: its page changes the language and the colours at once, and the names of the controls with them
        for name in sorted(PageName, key=lambda name: name.name == "APPEARANCE"):
            here = is_page_allowed_for_method(name, method) or method == "every other page"
            if name in done or not here or _shard_of(name.name) != SHARD or (ONLY and name.name not in ONLY.split(",")):
                continue
            done.add(name)
            if name.name.startswith("TELEGRAM"):
                # it starts with the program, sooner or later; while it works, its fields are grey and its button says «stop»
                subprocess.run([*client, "telegram", "stop"], capture_output=True)
                time.sleep(1)
            pressing.set()
            try:
                Presser(window, name).open()
            finally:
                walk._in_window(lambda: _close_everything(window))
                pressing.clear()
            report["pages"].append(name.name)
            OUT.with_suffix(".part").write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")


def _main() -> None:
    try:
        _walk()
        report["finished"] = True
    except BaseException:
        walk._note_crash(*sys.exc_info())
    finally:
        report["own_hands"] = sorted(set(report["own_hands"]))
        OUT.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    threading.Thread(target=_main, daemon=True, name="press-everything").start()
    sys.argv = [str(SOURCE / "main.py")]
    runpy.run_path(str(SOURCE / "main.py"), run_name="__main__")
