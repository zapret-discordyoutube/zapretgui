"""The window can do nothing by itself: the part of the architecture checks that leaves it no other way than a command.

Owner 2026-12-26: «проверь, что все кнопки покрыты командами, закрепи это тестами архитектуры проекта, чтобы больше такого не
происходило никогда». ``check_window_gives_commands`` looks at what the window imports from the core. Here are the ways around it:

- check_window_has_no_hands: files, processes, the network, the registry and the browser through Python or Qt, past the core;
- check_window_never_waits: a wait in the window freezes the program;
- module_names: a whole module of the core taken into the window («from settings import store») is written down name by name;
- check_workers_do_what_they_are_given: a background worker the window starts gets its work from outside, and that is a command;
- check_http_clients_share_certificates: every HTTPS connection takes the ready certificates (the crowd of threads of 2026-12-26).

That a press really leads to a command is seen by pressing: tests/test_e2e_every_control.py presses every control of every page.
"""

from __future__ import annotations

import ast
import builtins
import re
from collections.abc import Iterator
from pathlib import Path

from app import architecture_checks as base
from app.architecture_checks import Problem, _allowed_core_reads, _is_window_file

# ---- the hands

_HAND_MODULES = frozenset({
    "subprocess", "socket", "sqlite3", "shutil", "webbrowser", "ctypes", "winreg", "requests", "http", "urllib.request", "urllib3", "ftplib", "smtplib",
    "tempfile", "multiprocessing", "curl_cffi", "psutil", "win32api", "win32con", "win32gui",
})
_HAND_OS = frozenset({
    "startfile", "remove", "unlink", "rename", "replace", "makedirs", "mkdir", "rmdir", "removedirs", "system", "kill", "popen", "chmod", "link", "symlink",
    "truncate", "open", "execv", "spawnl", "putenv", "write",
})
_HAND_QT = frozenset({"QProcess", "QDesktopServices", "QSettings", "QFile", "QSaveFile", "QTemporaryFile", "QNetworkAccessManager", "QTcpSocket", "QUdpSocket", "QDir"})
_HAND_METHODS = frozenset({"write_text", "write_bytes", "unlink", "mkdir", "rmdir", "touch", "symlink_to", "hardlink_to", "chmod"})


def _nodes(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8-sig"))


def _window_ui_files(files: list[Path]) -> Iterator[Path]:
    """The files of the ui/ folders. The tray and the messages of Windows are the window too, but their work is the system itself."""
    for path in files:
        if "/ui/" in path.relative_to(base.REPO_ROOT).as_posix() and _is_window_file(path.relative_to(base.REPO_ROOT).as_posix()):
            yield path


def _own_hands(tree: ast.Module) -> Iterator[tuple[int, str]]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [item.name for item in node.names]
        elif isinstance(node, ast.ImportFrom) and not node.level:
            names = [node.module or "", *(f"{node.module}.{item.name}" for item in node.names)]
        else:
            names = []
        for name in names:
            if name in _HAND_MODULES or name.split(".")[0] in _HAND_MODULES:
                yield node.lineno, name
                break
            if name.rsplit(".", 1)[-1] in _HAND_QT and name.startswith("PyQt6"):
                yield node.lineno, name
        if not isinstance(node, ast.Call):
            continue
        function = node.func
        if isinstance(function, ast.Attribute):
            if isinstance(function.value, ast.Name) and function.value.id == "os" and function.attr in _HAND_OS:
                yield node.lineno, f"os.{function.attr}"
            elif function.attr in _HAND_METHODS:
                yield node.lineno, f".{function.attr}()"
        elif isinstance(function, ast.Name) and function.id == "open":
            yield node.lineno, "open()"


def check_window_has_no_hands(files: list[Path]) -> list[Problem]:
    """Файл, программа, сеть, реестр, браузер: всё это делает ядро по команде, а окно только рисует."""
    return [
        Problem(path, line, f"окно само делает работу ({what}): это действие ядра и команда (src/cli/commands), окно даёт её через commands или ui.given_commands")
        for path in _window_ui_files(files) for line, what in _own_hands(_nodes(path))
    ]


# ---- the wait


def _waits(tree: ast.Module) -> Iterator[tuple[int, str]]:
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        name, owner = node.func.attr, node.func.value
        if name == "sleep" and isinstance(owner, ast.Name) and owner.id == "time":
            yield node.lineno, "time.sleep"
        elif name in {"processEvents", "waitForFinished", "waitForStarted", "waitForDone", "waitForReadyRead"}:
            yield node.lineno, name
        elif name == "result" and (node.args or node.keywords or "future" in ast.unparse(owner).lower()):
            yield node.lineno, "Future.result"
        elif name in {"wait", "join"} and re.search(r"thread|worker|process|event|future", ast.unparse(owner), re.IGNORECASE):
            yield node.lineno, f"{ast.unparse(owner)[:40]}.{name}"


def check_window_never_waits(files: list[Path]) -> list[Problem]:
    """Пока окно ждёт, оно не отвечает: ждать должен фоновый поток, окно получает ответ сигналом."""
    return [
        Problem(path, line, f"окно ждёт ({what}) и на это время зависает: работу — в фоновый поток, ответ — сигналом")
        for path in _window_ui_files(files) if path.name not in _THREAD_FILES for line, what in _waits(_nodes(path))
    ]


# Background threads that look after the window, and the build of the first window: it lets the picture through for 8 ms at a time,
# before there is anything to press.
_THREAD_FILES = frozenset({"ui_freeze_watchdog.py", "python_lock_crowd.py", "window_presence.py", "startup_ui_metrics.py"})


# ---- a module of the core taken as a whole


def _is_module(name: str) -> bool:
    place = base.SRC_ROOT / Path(*name.split("."))
    return place.is_dir() or place.with_suffix(".py").is_file()


def module_names(tree: ast.Module, imports: list[tuple[int, str, str]]) -> list[tuple[int, str, str]]:
    """The imports of a file of the window, where a whole module is replaced by the names the file takes from it."""
    aliases: dict[str, tuple[int, str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and not node.level:
            aliases.update({item.asname or item.name: (node.lineno, f"{node.module}.{item.name}") for item in node.names if _is_module(f"{node.module}.{item.name}")})
        elif isinstance(node, ast.Import):
            aliases.update({item.asname: (node.lineno, item.name) for item in node.names if item.asname})
    modules = {module for _line, module in aliases.values()}
    names = [(line, module, name) for line, module, name in imports if f"{module}.{name}" not in modules and not (name == "*" and module in modules)]
    wanted = {module for _line, module, name in imports if name == "*"} | {f"{module}.{name}" for _line, module, name in imports}
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in aliases:
            module = aliases[node.value.id][1]
            if module in wanted:
                names.append((node.lineno, module, node.attr))
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "getattr" and node.args:
            owner = node.args[0]
            if isinstance(owner, ast.Name) and owner.id in aliases and aliases[owner.id][1] in wanted:
                known = len(node.args) > 1 and isinstance(node.args[1], ast.Constant)
                names.append((node.lineno, aliases[owner.id][1], str(node.args[1].value) if known else "getattr"))
    # a module handed on as an object, or imported for nothing we can see, is the whole module again
    seen = {module for _line, module, _name in names}
    names += [(line, module, "*") for line, module in aliases.values() if module in wanted and module not in seen]
    return names


# ---- the workers

_WORKER_BASES = re.compile(r"\b(?:QThread|QRunnable)\b|Worker\b|Setting\b")
# What a worker may call besides the action it was given: its own small tools, none of them changes anything.
_WORKER_TOOLS = frozenset({"log", "super", "pyqtSignal", "user_run", "SocketCancel", "log_ui_timing_since", "_profile_setup_load_result"})
_WORKER_IMPORTS = frozenset({"utils.probe_gate", "utils.socket_cancel", "dns", "log.log"})


def check_workers_do_what_they_are_given(allowed: dict[str, set[str]] | None = None) -> list[Problem]:
    """Работник, которого запускает окно, не знает, что делать: действие ему передают, и это команда. 26.12.2026 так нашлась
    проверка сайта после «Применить»: работник сам ходил по сети и запускал браузер, а в журнале команды не было."""
    problems: list[Problem] = []
    for module, names in (allowed if allowed is not None else _allowed_core_reads()).items():
        path = (base.SRC_ROOT / Path(*module.split("."))).with_suffix(".py")
        if not path.is_file():
            continue
        for node in _nodes(path).body:
            if not isinstance(node, ast.ClassDef) or node.name not in names or not _WORKER_BASES.search(" ".join(map(ast.unparse, node.bases))):
                continue
            for part in ast.walk(node):
                what = ""
                if isinstance(part, ast.ImportFrom) and part.module not in _WORKER_IMPORTS:
                    what = f"import {part.module}"
                elif isinstance(part, ast.Import):
                    what = f"import {part.names[0].name}"
                elif isinstance(part, ast.Call) and isinstance(part.func, ast.Name) and part.func.id not in _WORKER_TOOLS and not hasattr(builtins, part.func.id):
                    what = f"{part.func.id}()"
                if what:
                    problems.append(Problem(
                        path, part.lineno, f"{node.name} сам делает работу ({what}), а запускает его окно: передайте действие снаружи, командой (create_…_worker в ui.section_commands)",
                    ))
    return problems


# ---- the certificates

_OWN_HTTP = re.compile(r"\brequests\.(?:Session|session|get|post|put|head|delete|patch|request)\(|\bHTTPAdapter\(|\burllib3\.(?:PoolManager|request)\b")
HTTP_HOME = "src/utils/http_session.py"


def check_http_clients_share_certificates(files: list[Path]) -> list[Problem]:
    """Один клиент requests на программу: свой разбирает сертификаты заново на каждое соединение, и толпа таких потоков
    26.12.2026 останавливала окно на 22 секунды."""
    problems: list[Problem] = []
    for path in files:
        rel = path.relative_to(base.REPO_ROOT).as_posix()
        if rel in {HTTP_HOME, "src/app/window_checks.py"}:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
            if _OWN_HTTP.search(line) and not line.lstrip().startswith(("#", "*", "-", "\"")) and "``" not in line:
                problems.append(Problem(path, number, f"HTTP-клиента даёт только {HTTP_HOME} (new_session, get): там готовые сертификаты", line))
    return problems


__all__ = [
    "check_http_clients_share_certificates", "check_window_has_no_hands", "check_window_never_waits", "check_workers_do_what_they_are_given", "module_names",
]
