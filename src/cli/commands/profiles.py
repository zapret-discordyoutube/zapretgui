"""profile list / on / off / copy / delete: the profiles of the selected preset."""

from __future__ import annotations

from cli.model import Command, CommandCall, CommandFailed, CommandResult
from cli.names import pick_one


def _row(item) -> dict:
    return {
        "name": str(item.display_name),
        "enabled": bool(item.enabled),
        "in_preset": bool(item.in_preset),
        "strategy": str(item.strategy_name or item.strategy_id or ""),
        "key": str(item.key),
    }


def list_profiles(core, call: CommandCall) -> CommandResult:
    method = core.preset_method(call.option("--mode"))
    payload = core.profile.list_profiles(method)
    wanted = call.text.casefold()
    rows = [
        _row(item)
        for item in payload.items
        if (item.in_preset or call.has("--all")) and (not wanted or wanted in str(item.display_name).casefold())
    ]
    lines = []
    for row in rows:
        mark = "вкл " if row["enabled"] else "выкл" if row["in_preset"] else "нет "
        lines.append(f"{mark}  {row['name']}" + (f"  [{row['strategy']}]" if row["strategy"] else ""))
    return CommandResult(
        "\n".join(lines) or "Ничего не найдено.",
        {"mode": method, "preset": str(payload.selected_preset_file_name or ""), "profiles": rows},
    )


def _target(core, method: str, call: CommandCall, *, may_add: bool = False) -> tuple[str, str]:
    """(key, name). ``--key`` is exact and may also name a template that is not in the preset yet; a name does so only with
    ``may_add``: «profile on» puts it into the preset, as the switch of the page does, every other command needs it there."""
    key = call.option("--key")
    if key:
        return key, key
    if not call.words:
        raise CommandFailed("Назовите профиль, список: profile list.")
    items = list(core.profile.list_profiles(method).items)

    def _pick(in_preset: bool):
        found = [item for item in items if bool(item.in_preset) is in_preset]
        return pick_one(call.text, found, names=lambda entry: (entry.display_name, entry.profile_name), what="Профиль")

    try:
        item = _pick(True)
    except CommandFailed as refusal:
        if refusal.data.get("candidates"):
            raise
        item = _pick(False)
        if not may_add:
            name = str(item.display_name)
            raise CommandFailed(f"Профиля «{name}» в этом пресете нет. Добавить: profile on {name}.", data={"not_in_preset": name}) from None
    return str(item.key), str(item.display_name)


def _gone(name: str) -> CommandFailed:
    return CommandFailed(f"Профиль «{name}» не найден в пресете: пресет изменился, повторите команду.", data={"not_found": True})


def _switch(core, call: CommandCall, enabled: bool) -> CommandResult:
    method = core.preset_method(call.option("--mode"))
    key, name = _target(core, method, call, may_add=enabled)
    new_key = core.profile.set_profile_enabled(
        method, key, enabled, filter_kind=call.option("--filter-kind"), filter_value=call.option("--filter-value"),
    )
    if not new_key:
        raise _gone(name)
    word = "включён" if enabled else "выключен"
    return CommandResult(f"Профиль «{name}» {word}.", {"profile": name, "enabled": enabled, "key": str(new_key)})


def enable(core, call: CommandCall) -> CommandResult:
    return _switch(core, call, True)


def disable(core, call: CommandCall) -> CommandResult:
    return _switch(core, call, False)


def copy(core, call: CommandCall) -> CommandResult:
    method = core.preset_method(call.option("--mode"))
    key, name = _target(core, method, call)
    new_key = core.profile.duplicate_profile(method, key)
    if not new_key:
        raise _gone(name)
    return CommandResult(f"Сделана копия профиля «{name}».", {"profile": name, "key": str(new_key)})


def delete(core, call: CommandCall) -> CommandResult:
    method = core.preset_method(call.option("--mode"))
    key, name = _target(core, method, call)
    if not core.profile.delete_profile(method, key):
        raise _gone(name)
    return CommandResult(f"Профиль «{name}» удалён из пресета.", {"profile": name, "deleted": True})


_ONE = ("--mode", "--key")
_FILTER = ("--filter-kind", "--filter-value")
COMMANDS = (
    Command(("profile", "list"), "профили выбранного пресета (--all: и те, которых в нём нет)", list_profiles,
            usage="[часть имени]", takes_words=True, flags=("--all",), options=("--mode",)),
    Command(("profile", "on"), "включить профиль (которого в пресете нет, добавит)", enable, usage="<имя>", takes_words=True, options=(*_ONE, *_FILTER), changes=True, writes=True),
    Command(("profile", "off"), "выключить профиль", disable, usage="<имя>", takes_words=True, options=(*_ONE, *_FILTER), changes=True, writes=True),
    Command(("profile", "copy"), "сделать копию профиля", copy, usage="<имя>", takes_words=True, options=_ONE, changes=True, writes=True),
    Command(("profile", "delete"), "удалить профиль из пресета", delete, usage="<имя>", takes_words=True, options=_ONE, changes=True, writes=True),
)
