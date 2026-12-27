"""open …: a folder of the program or a page in the browser, on the computer where the program runs."""

from __future__ import annotations

from cli.model import EXIT_USAGE, Command, CommandCall, CommandFailed, CommandResult


def _program_folder(_core):
    from main.commands import open_program_folder

    return open_program_folder()


FOLDERS = {
    "folder": ("папка программы", _program_folder),
    "logs": ("папка журналов", lambda core: core.logs.open_logs_folder()),
    "presets": ("папка своих пресетов", lambda core: core.presets.open_user_presets_folder(core.preset_method())),
    "fakes": ("папка своих фейков", lambda core: core.fakes.open_user_fakes_folder()),
    "update-channel": ("канал с обновлениями", lambda core: _update_channel(core)),
}


def _update_channel(core):
    from config.build_info import CHANNEL

    return core.updater.open_update_channel(CHANNEL)


def _places() -> dict:
    from about.links import PLACES

    return {**{name: title for name, (title, _open) in FOLDERS.items()}, **{name: place.title for name, place in PLACES.items()}}


def open_place(core, call: CommandCall) -> CommandResult:
    from about.links import PLACES

    places = _places()
    name = call.text.casefold()
    if name in {"", "list"}:
        width = max(map(len, places))
        rows = [{"name": key, "title": title} for key, title in places.items()]
        return CommandResult("\n".join(f"{row['name'].ljust(width)}  {row['title']}" for row in rows), {"places": rows})
    if name not in places:
        raise CommandFailed(f"Нет «{call.text}», список: open list.", code=EXIT_USAGE)
    result = FOLDERS[name][1](core) if name in FOLDERS else PLACES[name].open()
    if getattr(result, "ok", True) is False:
        reason = str(getattr(result, "message", "") or "система не открыла ссылку")
        raise CommandFailed(f"Не открылось: {reason}.", payload=result)
    if name == "premium-bot":
        core.premium.expect_payment()  # a person goes there to pay: the answer of the server is asked more often for a while
    return CommandResult(f"Открыто: {places[name]}.", {"name": name}, payload=result)


def open_url(core, call: CommandCall) -> CommandResult:
    """A link shown in the window. From outside only web pages: the program has more rights than its caller may have."""
    from app.external_actions import open_url as open_in_browser

    if not call.from_window and not call.text.casefold().startswith(("https://", "http://")):
        raise CommandFailed("open url: нужна ссылка http или https.", code=EXIT_USAGE)
    result = open_in_browser(call.text)
    if not result.ok:
        raise CommandFailed(f"Ссылка не открылась: {result.error}.", payload=result)
    return CommandResult("Ссылка открыта.", {"url": call.text}, payload=result)


COMMANDS = (
    Command(("open",), "открыть папку или страницу; список: open list", open_place, usage="<что>", takes_words=True, changes=True),
    Command(("open", "url"), "ссылка в браузере", open_url, usage="<ссылка>", takes_words=True, changes=True, hidden=True),
)
