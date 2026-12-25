"""preset folder / profile folder: the folders of the two lists. They sort the list on the page, the engine does not see them."""

from __future__ import annotations

from cli.commands.files import _preset
from cli.commands.profiles import _target
from cli.model import EXIT_USAGE, Command, CommandCall, CommandFailed, CommandResult
from cli.names import pick_one

ACTIONS = ("list", "new", "rename", "delete", "put", "up", "down", "reset")


class _Presets:
    def __init__(self, core, call: CommandCall) -> None:
        from settings.mode import ENGINE_BY_LAUNCH_METHOD

        self.core, self.call = core, call
        self.scope = ENGINE_BY_LAUNCH_METHOD[core.preset_method(call.option("--mode"))]

    def state(self) -> dict:
        return self.core.presets.load_preset_folder_state(self.scope)

    def act(self, action: str, *args):
        return self.core.presets.run_folder_action(action, self.scope, *args)

    def reset(self) -> None:
        self.act("reset")

    def put(self, name: str, folder: str) -> tuple[str, bool]:
        _method, file_name = _preset(self.core, CommandCall(words=(name,), options=self.call.options))
        return file_name, bool(self.core.presets.run_list_action("move_to_folder", self.scope, file_name, folder))


class _Profiles:
    def __init__(self, core, call: CommandCall) -> None:
        self.core, self.call = core, call

    def state(self) -> dict:
        from profile.folders import load_profile_folder_state

        return load_profile_folder_state()

    def act(self, action: str, *args):
        return self.core.profile.run_folder_action(action, *args)

    def reset(self) -> None:
        self.act("reset", self.core.preset_method(self.call.option("--mode")))

    def put(self, name: str, folder: str) -> tuple[str, bool]:
        method = self.core.preset_method(self.call.option("--mode"))
        key, title = _target(self.core, method, CommandCall(words=(name,), options=self.call.options))
        return title, bool(self.core.profile.move_profile_to_folder(method, key, folder))


def _folders(section) -> list[dict]:
    return [{"key": str(key), "name": str(data.get("name") or key), "system": bool(data.get("system"))} for key, data in section.state()["folders"].items()]


def _named(section, wanted: str) -> dict:
    return pick_one(wanted, _folders(section), names=lambda row: (row["name"], row["key"]), what="Папка")


def _folder(section_class, words: str):
    def _run(core, call: CommandCall) -> CommandResult:
        section = section_class(core, call)
        action, name = (call.words[0], " ".join(call.words[1:])) if call.words else ("list", "")
        if action not in ACTIONS or (action not in {"list", "reset"} and not name):
            raise CommandFailed(f"{words} {'|'.join(ACTIONS)} <имя>.", code=EXIT_USAGE)
        if action == "list":
            rows = _folders(section)
            return CommandResult("\n".join(row["name"] for row in rows), {"folders": rows})
        if action == "reset":
            section.reset()
            return CommandResult("Папки вернулись к исходному виду.", {"folders": _folders(section)})
        if action == "new":
            key = str(section.act("create", name) or "")
            if not key:
                raise CommandFailed(f"Папка «{name}» не создана.")
            return CommandResult(f"Папка «{name}» создана.", {"key": key, "name": name})
        if action == "put":
            if not call.option("--folder"):
                raise CommandFailed(f"{words} put <имя> --folder ПАПКА.", code=EXIT_USAGE)
            folder = _named(section, call.option("--folder"))
            title, moved = section.put(name, folder["key"])
            return CommandResult(f"{title}: {'теперь' if moved else 'уже'} в папке «{folder['name']}».", {"name": title, "folder": folder["key"], "moved": moved})
        folder = _named(section, name)
        if action in {"up", "down"}:
            moved = bool(section.act("move_step", folder["key"], -1 if action == "up" else 1))
            return CommandResult(f"Папка «{folder['name']}» {'передвинута' if moved else 'уже на краю списка'}.", {"key": folder["key"], "moved": moved})
        if action == "rename" and not call.option("--to"):
            raise CommandFailed(f"{words} rename <имя> --to НОВОЕ.", code=EXIT_USAGE)
        done = section.act("rename", folder["key"], call.option("--to")) if action == "rename" else section.act("delete", folder["key"])
        if not done:
            raise CommandFailed(f"Папку «{folder['name']}» изменить нельзя.")
        return CommandResult(f"Папка «{folder['name']}» {'переименована' if action == 'rename' else 'удалена, её содержимое осталось в списке'}.", {"key": folder["key"]})

    return _run


COMMANDS = tuple(
    Command((section, "folder"), f"папки списка {what}: {', '.join(ACTIONS)}", _folder(section_class, f"{section} folder"), usage="[действие] [имя]",
            takes_words=True, options=("--mode", "--to", "--folder"), changes=True, writes=True)
    for section, what, section_class in (("preset", "пресетов", _Presets), ("profile", "профилей", _Profiles))
)
