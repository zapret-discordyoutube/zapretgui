"""window …: show it, hide it, open a page, take a picture. For a check without a mouse and for an agent that shows something to a person."""

from __future__ import annotations

from pathlib import Path

from cli.model import EXIT_USAGE, Command, CommandCall, CommandFailed, CommandResult
from cli.names import pick_one


def _ask(core, name: str, *args):
    return core.in_window_thread(lambda: core.window.do(name, *args))


def state(core, _call: CommandCall) -> CommandResult:
    data = dict(_ask(core, "state"))
    return CommandResult(f"Окно {'на экране' if data['visible'] else 'спрятано'}, страница: {data['page'] or 'ещё не открыта'}.", data)


def show(core, _call: CommandCall) -> CommandResult:
    _ask(core, "show")
    return CommandResult("Окно показано.")


def hide(core, _call: CommandCall) -> CommandResult:
    if not _ask(core, "hide"):
        raise CommandFailed("Окно не спрятано: значка в трее нет.")
    return CommandResult("Окно спрятано в трей, обход работает как работал.")


def pages(core, _call: CommandCall) -> CommandResult:
    rows = list(_ask(core, "pages"))
    width = max(len(row["name"]) for row in rows)
    return CommandResult("\n".join(f"{row['name'].ljust(width)}  {row['title']}" for row in rows), {"pages": rows})


def open_page(core, call: CommandCall) -> CommandResult:
    if not call.words:
        raise CommandFailed("window open <страница>, список: window pages.", code=EXIT_USAGE)
    page = pick_one(call.text, _ask(core, "pages"), names=lambda row: (row["name"], row["title"]), what="Страница")
    if not _ask(core, "open_page", page["name"]):
        raise CommandFailed(f"Страница «{page['title']}» не открылась, причина в журнале (log).")
    return CommandResult(f"Открыта страница «{page['title']}».", {"page": page["name"]})


def shot(core, call: CommandCall) -> CommandResult:
    target = Path(call.option("--to")) if call.option("--to") else None
    if target is None or target.suffix.lower() != ".png" or not target.is_absolute():
        raise CommandFailed("window shot --to ПОЛНЫЙ_ПУТЬ.png.", code=EXIT_USAGE)
    size = _ask(core, "shot", str(target))
    if not size:
        raise CommandFailed("Снимок не записан: проверьте путь.")
    return CommandResult(f"Снимок окна: {target}.", {"file": str(target), "width": size[0], "height": size[1]})


def tour(core, _call: CommandCall) -> CommandResult:
    _ask(core, "show")
    if not _ask(core, "tour"):
        raise CommandFailed("Экскурсия не началась.")
    return CommandResult("Экскурсия по программе началась.")


COMMANDS = (
    Command(("window", "status"), "на экране ли окно и какая страница открыта", state),
    Command(("window", "show"), "показать окно", show, changes=True),
    Command(("window", "hide"), "спрятать окно в трей", hide, changes=True),
    Command(("window", "pages"), "какие страницы есть в текущем режиме", pages),
    Command(("window", "open"), "открыть страницу", open_page, usage="<страница>", takes_words=True, changes=True),
    Command(("window", "shot"), "снимок окна в файл .png", shot, options=("--to",), changes=True),
    Command(("window", "tour"), "экскурсия по программе", tour, changes=True),
)
