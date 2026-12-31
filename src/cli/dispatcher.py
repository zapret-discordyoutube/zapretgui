"""Words in, exit code and text out. Nothing raised here may reach the channel."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from cli.catalog import COMMANDS, find, help_rows, help_text
from cli.model import EXIT_FAILED, EXIT_OK, EXIT_USAGE, CommandCall, CommandFailed, CommandOutcome, CommandResult
from log.log import log

MAX_TIMEOUT_S = 600.0
HELP_WORDS = frozenset({"help", "--help", "-h", "/?"})


class UsageError(Exception):
    """The words do not make a command."""


@dataclass(frozen=True, slots=True)
class _Parsed:
    words: tuple[str, ...]
    flags: frozenset[str]
    options: dict[str, str]
    timeout: float | None


VALUE_OPTIONS = frozenset(name for command in COMMANDS for name in command.options)


def _parse(args) -> _Parsed:
    words: list[str] = []
    flags: set[str] = set()
    options: dict[str, str] = {}
    timeout = None
    queue = [str(arg) for arg in args]
    only_words = False
    while queue:
        arg = queue.pop(0)
        if only_words or not arg.startswith("--") or arg in HELP_WORDS:
            words.append(arg)
        elif arg == "--":
            only_words = True
        elif arg == "--json":
            continue  # the shape of the answer: execute() looks at it
        elif arg in VALUE_OPTIONS:
            if not queue:
                raise UsageError(f"После {arg} нужно значение.")
            options[arg] = queue.pop(0)
        elif arg == "--timeout":
            try:
                timeout = float(queue.pop(0))
            except (IndexError, ValueError):
                timeout = -1.0
            if not 0 < timeout <= MAX_TIMEOUT_S:  # NaN fails here too
                raise UsageError(f"После --timeout нужно число секунд от 1 до {MAX_TIMEOUT_S:.0f}.")
        else:
            flags.add(arg)
    return _Parsed(tuple(words), frozenset(flags), options, timeout)


def _first_line(text: str) -> str:
    return text.splitlines()[0][:200] if text else ""


@dataclass(slots=True)
class Dispatcher:
    core: Any
    _writes: threading.Lock = field(default_factory=threading.Lock)

    def execute(self, args) -> tuple[int, str]:
        """For the channel: the exit code and the text (or JSON) to print."""
        outcome = self.dispatch(args)
        if "--json" not in args:
            return outcome.code, outcome.text
        answer = {"ok": outcome.ok, "code": outcome.code, "command": outcome.name, "message": _first_line(outcome.text), "data": outcome.data}
        # only ASCII inside: Windows consoles read the answer in the old OEM code page
        return outcome.code, json.dumps(answer, default=str)

    def dispatch(self, args, *, from_window: bool = False, attachment: Any = None) -> CommandOutcome:
        started = time.monotonic()
        words = [str(arg) for arg in args]
        source = "окно" if from_window else "zapret-cli"
        shown = self._for_journal(words)[:200]
        error = payload = None
        quiet = False
        try:
            name, result, quiet = self._run(_parse(words), from_window=from_window, attachment=attachment, begin=lambda: log(f"⌨ Команда ({source}) «{shown}»: началась", "INFO"))
            code, text, data, payload = EXIT_OK, result.text, result.data, result.payload
        except UsageError as exc:
            name, code, text, data = "?", EXIT_USAGE, f"{exc}\nСписок команд: help", {}
        except CommandFailed as exc:
            name, code, text, data, payload = self._name(words), exc.code, str(exc), exc.data, exc.payload
        except Exception as exc:  # noqa: BLE001 - the answer must go back whatever happened
            name, code, text, data, error = self._name(words), EXIT_FAILED, f"Ошибка программы: {exc}", {}, exc
            # a button reports its failure itself (the worker logs it as an error and the window shows it)
            log(f"Команда «{name}» упала: {type(exc).__name__}: {exc}", "INFO" if from_window else "❌ ERROR")
        spent = (time.monotonic() - started) * 1000
        if code != EXIT_USAGE:
            self._report(name, code, text, spent, broken=error is not None)
        log(
            f"⌨ Команда ({source}) «{shown}»: код {code}, {spent:.0f} мс" + (f" | {_first_line(text)}" if code else ""),
            # the window reads its pages all the time: only what changes something is worth a line of the usual journal
            "DEBUG" if quiet and from_window else "INFO",
        )
        return CommandOutcome(name=name, code=code, text=text, data=data, payload=payload, error=error)

    @staticmethod
    def _report(name: str, code: int, text: str, ms: float, *, broken: bool) -> None:
        """Every button is a command: one place sees what did not work in any part of the program."""
        from reports import features

        command, _rest = find(name.split())
        features.command(name, failed=code != EXIT_OK, error=_first_line(text), ms=ms, long=bool(command and command.long), broken=broken)

    @staticmethod
    def _for_journal(args: list[str]) -> str:
        command, rest = find([arg for arg in args if not arg.startswith("--")])
        if command is None or command.private_after is None or len(rest) <= command.private_after:
            return " ".join(args)
        return " ".join((*command.path, *rest[: command.private_after], "…"))

    @staticmethod
    def _name(args) -> str:
        command, _rest = find([str(arg) for arg in args if not str(arg).startswith("--")])
        return command.name if command else "?"

    def _run(self, parsed: _Parsed, *, from_window: bool, attachment: Any, begin: Callable[[], None]) -> tuple[str, CommandResult, bool]:
        words = parsed.words
        if not words or words[0].casefold() in HELP_WORDS:
            prefix = " ".join(words[1:])
            rows = [
                {"command": c.name, "usage": c.usage, "flags": list(c.flags), "summary": c.summary, "changes": c.changes}
                for c in help_rows(prefix)
            ]
            return "help", CommandResult(help_text(prefix), {"commands": rows}), True
        command, rest = find(words)
        if command is None:
            section = help_rows(words[0])
            if section:
                raise UsageError(f"Нет команды «{' '.join(words)}».\n{help_text(words[0])}")
            raise UsageError(f"Нет команды «{' '.join(words)}».")
        if command.window_only and not from_window:
            raise UsageError(f"Команду «{command.name}» даёт только окно программы.")
        unknown = sorted((parsed.flags - set(command.flags)) | (set(parsed.options) - set(command.options)))
        if unknown:
            raise UsageError(f"Команда «{command.name}» не знает {', '.join(unknown)}.")
        if rest and not command.takes_words:
            raise UsageError(f"Лишние слова после «{command.name}»: {' '.join(rest)}.")
        call = CommandCall(
            words=rest, flags=parsed.flags, options=parsed.options, timeout=parsed.timeout, from_window=from_window, attachment=attachment,
        )
        if command.long:
            begin()  # a check that hangs or dies with the program would leave no trace otherwise
        if not command.writes:
            return command.name, command.run(self.core, call), not command.changes
        with self._writes:
            return command.name, command.run(self.core, call), False


__all__ = ["Dispatcher", "UsageError"]
