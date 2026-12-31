"""No place of the program steps over an error without a word (owner 2026-12-31; the reason stands in utils.hidden_errors)."""

from __future__ import annotations

import ast
from pathlib import Path

# The journal and the reports themselves cannot tell about their own errors through themselves; the last steps of the exit run
# when the journal is closed; the helper with root rights and the updater also work without the rest of the program.
_ALONE = ("log/", "reports/", "config/", "zapret_update/", "platforms/linux/helper/", "utils/hidden_errors.py", "utils/exit_steps.py")
_BROAD = frozenset({"Exception", "BaseException"})
_TELLS = frozenset({"warning", "error", "exception", "emit", "_emit", "print", "hidden_error"})


def _called(node: ast.Call) -> str:
    return node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")


def _is_silent(handler: ast.ExceptHandler) -> bool:
    if handler.type is not None and ast.unparse(handler.type) not in _BROAD:
        return False  # a named error is expected here
    for node in (inner for statement in handler.body for inner in ast.walk(statement)):
        if isinstance(node, ast.Raise) or (isinstance(node, ast.Name) and handler.name and node.id == handler.name):
            return False
        if isinstance(node, ast.Call) and (_called(node) in _TELLS or "log" in _called(node).lower()):
            return False
    return True


def silent_places(source: str) -> list[int]:
    return [node.lineno for node in ast.walk(ast.parse(source)) if isinstance(node, ast.ExceptHandler) and _is_silent(node)]


def places_without_a_word(root: Path, files: list[Path]) -> list[tuple[Path, int, str]]:
    return [
        (path, line, "ошибка пропадает молча: первой строкой except вызовите utils.hidden_errors.hidden_error()")
        for path in files
        if path.is_relative_to(root) and not path.relative_to(root).as_posix().startswith(_ALONE)
        for line in silent_places(path.read_text(encoding="utf-8-sig"))
    ]


__all__ = ["places_without_a_word", "silent_places"]
