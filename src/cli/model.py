"""The words of the command layer: a command, its call, its result, its failure."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

EXIT_OK = 0
EXIT_FAILED = 1  # the program tried and it did not work out
EXIT_USAGE = 2  # no such command or wrong words
EXIT_NOT_RUNNING = 3  # the client found no running program
EXIT_TIMEOUT = 4  # the program accepted the command, the result did not come in time


class CommandFailed(Exception):
    """The command did not work out for a reason a person can read. Not an error of the program."""

    def __init__(self, message: str, *, code: int = EXIT_FAILED, data: dict[str, Any] | None = None, payload: Any = None) -> None:
        super().__init__(message)
        self.payload = payload
        self.code = int(code)
        self.data = dict(data or {})


@dataclass(frozen=True, slots=True)
class CommandCall:
    """One call: the free words after the name of the command and the switches."""

    words: tuple[str, ...] = ()
    flags: frozenset[str] = frozenset()
    options: dict[str, str] = field(default_factory=dict)
    timeout: float | None = None
    from_window: bool = False  # a button of this program, not the channel
    # Only from the window: what words cannot carry (the text of the editor, a progress callback, a cancel object).
    attachment: Any = None

    @property
    def text(self) -> str:
        """The free words as one name: ``preset select Default v1`` works without quotes."""
        return " ".join(self.words).strip()

    def has(self, flag: str) -> bool:
        return flag in self.flags

    def option(self, name: str) -> str:
        return str(self.options.get(name, "") or "").strip()


@dataclass(frozen=True, slots=True)
class CommandResult:
    text: str
    data: dict[str, Any] = field(default_factory=dict)
    payload: Any = None  # the object of the core behind ``data``, for the window only


@dataclass(frozen=True, slots=True)
class CommandOutcome:
    """What came out of a call, for the channel and for a button alike."""

    name: str
    code: int
    text: str
    data: dict[str, Any] = field(default_factory=dict)
    payload: Any = None
    error: Exception | None = None  # only for a failure nobody expected

    @property
    def ok(self) -> bool:
        return self.code == EXIT_OK


@dataclass(frozen=True, slots=True)
class Command:
    path: tuple[str, ...]  # ("preset", "select")
    summary: str
    run: Callable[[Any, CommandCall], CommandResult]  # (CliCore, CommandCall)
    usage: str = ""  # the free words, for the help: "<имя>"
    takes_words: bool = False
    flags: tuple[str, ...] = ()
    options: tuple[str, ...] = ()  # switches that take a value: "--mode"
    changes: bool = False  # changes something, not only tells
    writes: bool = False  # writes presets: such commands run one at a time
    private_after: int | None = None  # the journal shows only so many free words: the rest may be a secret
    hidden: bool = False  # a small service of the window itself: works, but the help does not name it
    long: bool = False  # goes on for many seconds or minutes: the journal has a line about its beginning too
    window_only: bool = False  # needs an object of a page (CommandCall.attachment): refused from outside

    @property
    def name(self) -> str:
        return " ".join(self.path)


__all__ = [
    "EXIT_FAILED",
    "EXIT_NOT_RUNNING",
    "EXIT_OK",
    "EXIT_TIMEOUT",
    "EXIT_USAGE",
    "Command",
    "CommandCall",
    "CommandFailed",
    "CommandOutcome",
    "CommandResult",
]
