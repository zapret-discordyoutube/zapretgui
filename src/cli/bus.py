"""How the window gives commands. The words are the same as in the console, only without a channel in between."""

from __future__ import annotations

import threading
from collections.abc import Callable

from cli.dispatcher import Dispatcher
from cli.model import CommandOutcome


def _in_new_thread(job: Callable[[], None]) -> None:
    threading.Thread(target=job, daemon=True, name="cli-window-command").start()


class CommandBus:
    def __init__(self, dispatcher: Dispatcher, *, spawn: Callable[[Callable[[], None]], None] = _in_new_thread) -> None:
        self.dispatcher = dispatcher
        self._spawn = spawn

    @staticmethod
    def _args(name: str, word: str, flags, options) -> list[str]:
        args = [*str(name).split(), *flags]
        for option, value in options.items():
            if str(value or "").strip():
                args += [option, str(value)]
        return [*args, "--", word] if word else args

    def run(self, name: str, word: str = "", *, flags=(), options=None) -> CommandOutcome:
        """Runs the command and waits. Only for background workers: the window thread uses ``submit``."""
        from core.background.ui_thread_guard import ensure_background_thread

        ensure_background_thread(f"команда «{name}»")
        return self.dispatcher.dispatch(self._args(name, word, flags, options or {}), from_window=True)

    def submit(
        self,
        name: str,
        word: str = "",
        *,
        flags=(),
        options=None,
        on_done: Callable[[CommandOutcome], None] | None = None,
    ) -> None:
        """Gives the command and returns at once; ``on_done`` is called in the window thread."""
        args = self._args(name, word, flags, options or {})

        def _job() -> None:
            outcome = self.dispatcher.dispatch(args, from_window=True)
            if on_done is not None:
                self.dispatcher.core.ui_state.post_to_ui_thread(lambda: on_done(outcome))

        self._spawn(_job)


__all__ = ["CommandBus"]
