"""The one list of commands: the dispatcher, the help and the tests read it."""

from __future__ import annotations

from cli.commands import check, dns, edits, files, fixes, folders, hosts, launch, look, open, orchestra, premium, presets, profiles, program, service, settings, telegram, window, words
from cli.model import Command

COMMANDS: tuple[Command, ...] = (
    *program.COMMANDS, *launch.COMMANDS, *presets.COMMANDS, *profiles.COMMANDS,
    *hosts.COMMANDS, *dns.COMMANDS, *settings.COMMANDS, *telegram.COMMANDS,
    *service.COMMANDS, *files.COMMANDS, *check.COMMANDS, *edits.COMMANDS, *orchestra.COMMANDS, *premium.COMMANDS,
    *look.COMMANDS, *open.COMMANDS, *fixes.COMMANDS, *words.COMMANDS, *folders.COMMANDS,
    *window.COMMANDS,
)


def find(words) -> tuple[Command | None, tuple[str, ...]]:
    """The command with the longest matching name and the words left after it."""
    lowered = tuple(str(word).casefold() for word in words)
    best = None
    for command in COMMANDS:
        size = len(command.path)
        if lowered[:size] == command.path and (best is None or size > len(best.path)):
            best = command
    return best, tuple(words[len(best.path):]) if best else tuple(words)


def help_rows(prefix: str = "") -> list[Command]:
    text = str(prefix or "").strip().casefold()
    return [command for command in COMMANDS if not command.hidden and (not text or command.name.startswith(text))]


def help_text(prefix: str = "") -> str:
    rows = help_rows(prefix) or help_rows()
    titles = [" ".join(part for part in (command.name, command.usage, *(f"[{flag}]" for flag in command.flags), *(f"[{name} …]" for name in command.options)) if part) for command in rows]
    width = max(len(title) for title in titles)
    lines = ["Команды программы Zapret:", ""]
    lines += [f"  {title.ljust(width)}  {command.summary}" for title, command in zip(titles, rows)]
    lines += [
        "",
        "Для любой команды: --json (ответ в JSON), --timeout СЕКУНД (сколько ждать запуска или остановки).",
        "Код выхода: 0 получилось, 1 не получилось, 2 неверная команда, 3 программа не запущена, 4 не дождались.",
    ]
    return "\n".join(lines)


__all__ = ["COMMANDS", "find", "help_rows", "help_text"]
