"""What the commands may ask of the window. The window fills it in when it is built; the commands know no widget."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from cli.model import CommandFailed

ACTIONS = ("show", "hide", "state", "pages", "open_page", "shot", "tour")


class WindowPort:
    def __init__(self) -> None:
        self._actions: dict[str, Callable[..., Any]] = {}

    def configure(self, **actions: Callable[..., Any]) -> None:
        assert set(actions) == set(ACTIONS), "each action of the window has its place"
        self._actions = dict(actions)

    def do(self, name: str, *args):
        """Called in the window thread (CliCore.in_window_thread)."""
        if name not in self._actions:
            raise CommandFailed("Окно программы ещё не собрано, повторите через пару секунд.")
        return self._actions[name](*args)


__all__ = ["ACTIONS", "WindowPort"]
