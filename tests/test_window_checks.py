"""The window has no way to do anything except a command: each way around it is noticed (app.window_checks)."""

from __future__ import annotations

import ast

import pytest

from app import architecture_checks as checks
from app import window_checks


@pytest.fixture
def tree(tmp_path, monkeypatch):
    for module in (checks, window_checks):
        monkeypatch.setattr(module, "REPO_ROOT", tmp_path)
        monkeypatch.setattr(module, "SRC_ROOT", tmp_path / "src")

    def _add(rel: str, text: str):
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n", encoding="utf-8")
        return path

    return _add


@pytest.mark.parametrize("line", (
    "import subprocess", "import ctypes", "from urllib.request import urlopen", "import requests", "import webbrowser", "from shutil import copy",
    "os.startfile(path)", "os.remove(path)", "open(path, 'w')", "Path(path).write_text(text)", "path.unlink()", "from PyQt6.QtCore import QProcess",
    "from PyQt6.QtGui import QDesktopServices", "from PyQt6.QtCore import QSettings", "import winreg", "from http.client import HTTPSConnection",
))
def test_the_window_has_no_hands_of_its_own(tree, line) -> None:
    assert window_checks.check_window_has_no_hands([tree("src/dns/ui/page.py", line)])
    assert not window_checks.check_window_has_no_hands([tree("src/dns/service.py", line)]), "the core does the work"


@pytest.mark.parametrize("line", ("os.path.join(a, b)", "dialog.open()", "text.replace('a', 'b')", "from PyQt6.QtCore import QObject, QTimer", "import os"))
def test_drawing_is_not_taken_for_work(tree, line) -> None:
    assert not window_checks.check_window_has_no_hands([tree("src/dns/ui/page.py", line)])


@pytest.mark.parametrize("line", (
    "time.sleep(1)", "app.processEvents()", "self._worker.wait()", "thread.join(2)", "future.result()", "pool.submit(job).result(timeout=5)", "self._done_event.wait(1)",
))
def test_the_window_never_waits(tree, line) -> None:
    assert window_checks.check_window_never_waits([tree("src/dns/ui/page.py", line)])
    assert not window_checks.check_window_never_waits([tree("src/dns/service.py", line)])


def test_joining_words_is_not_a_wait(tree) -> None:
    assert not window_checks.check_window_never_waits([tree("src/dns/ui/page.py", "', '.join(names)\nlayout.result()")])


def test_a_whole_module_is_named_function_by_function(tree) -> None:
    """«from settings import store» stood in the list as one word, and everything in the store was open to the window."""
    tree("src/settings/store.py", "def get_size(): ...\ndef set_size(): ...")

    def taken(source: str) -> set[tuple[str, str]]:
        path = tree("src/dns/ui/page.py", source)
        return {(module, name) for _line, module, name in checks._core_names_of(path, frozenset({"settings", "dns"}))}

    assert taken("from settings import store\nstore.get_size()") == {("settings.store", "get_size")}
    assert taken("import settings.store as kept\nkept.set_size()") == {("settings.store", "set_size")}
    assert taken("from settings import store\ngetattr(store, 'set_size')()") == {("settings.store", "set_size")}
    assert taken("from settings import store\ngetattr(store, name)()") == {("settings.store", "getattr")}
    assert taken("from settings import store\nrun(store)") == {("settings.store", "*")}
    assert taken("from settings.store import get_size") == {("settings.store", "get_size")}


@pytest.mark.parametrize("body", ("open_site(self._host)", "from blockcheck.browser import visit", "import socket"))
def test_a_worker_of_the_window_gets_its_work_from_outside(tree, body) -> None:
    """26.12.2026: the check after «Применить» went to the network and started a browser with no command at all."""
    tree("src/blockcheck/after.py", f"class CheckWorker(QThread):\n    def run(self):\n        {body}\n")
    assert window_checks.check_workers_do_what_they_are_given({"blockcheck.after": {"CheckWorker"}})
    tree("src/blockcheck/after.py", "class CheckWorker(QThread):\n    def run(self):\n        self.done.emit(str(self._action()))\n")
    assert not window_checks.check_workers_do_what_they_are_given({"blockcheck.after": {"CheckWorker"}})


@pytest.mark.parametrize("line", ("session = requests.Session()", "requests.get(url)", "adapter = HTTPAdapter()"))
def test_there_is_one_http_client(tree, line) -> None:
    assert window_checks.check_http_clients_share_certificates([tree("src/dns/service.py", line)])
    assert not window_checks.check_http_clients_share_certificates([tree(window_checks.HTTP_HOME, line)])
    assert not window_checks.check_http_clients_share_certificates([tree("src/dns/service.py", "except requests.Timeout as exc:\n    pass")])


def test_every_check_of_this_file_is_in_the_run() -> None:
    called = {node.func.attr for node in ast.walk(ast.parse(checks.THIS_FILE.read_text(encoding="utf-8"))) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)}
    assert {name for name in window_checks.__all__ if name.startswith("check_")} <= called
