"""The commands of the program for the parts of the window that nobody hands them to: a dialog, a notification, a mixin.

The assembly gives them once (main.window_runtime_setup). Before that, and in a test of one widget, there is a bus over an empty
core: a command that needs nothing of the core (a link, a repair of Windows) works, any other says what is missing.
"""

from __future__ import annotations

from types import SimpleNamespace

from cli.bus import CommandBus, payload_of

_given: CommandBus | None = None


def use_commands(commands) -> None:
    global _given
    _given = commands


def window_commands():
    if _given is not None:
        return _given
    from cli.core_port import CliCore
    from cli.dispatcher import Dispatcher

    state = SimpleNamespace(post_to_ui_thread=lambda action: action())
    return CommandBus(Dispatcher(CliCore(presets=None, profile=None, runtime=None, ui_state=state)))


def ask(name: str, word: str = "", **call):
    """Gives a command from a background worker and returns the object of the core behind the answer."""
    return payload_of(window_commands().run(name, word, **call))


def press(name: str, word: str = "", **call):
    """The same from the window thread, for a short action."""
    return payload_of(window_commands().peek(name, word, **call))


def open_link(url: str) -> None:
    """A link of the window; the browser starts beside it. A failure is a line of the journal: the command tells its reason."""
    window_commands().submit("open url", str(url or ""))


__all__ = ["ask", "open_link", "press", "use_commands", "window_commands"]
