"""preset list / current / select / show: the presets of the current mode."""

from __future__ import annotations

from cli.model import Command, CommandCall, CommandFailed, CommandResult
from cli.names import pick_one


def _names(manifest) -> tuple[str, str, str]:
    file_name = str(manifest.file_name or "")
    return file_name, file_name.removesuffix(".txt"), str(manifest.name or "")


def _find(core, method: str, wanted: str):
    return pick_one(wanted, core.presets.list_preset_manifests(method), names=_names, what="Пресет")


def _selected(core, method: str) -> str:
    return str(core.presets.get_selected_source_preset_file_name(method) or "")


def list_presets(core, call: CommandCall) -> CommandResult:
    method = core.preset_method(call.option("--mode"))
    selected = _selected(core, method)
    wanted = call.text.casefold()
    rows = [
        {
            "file": str(item.file_name),
            "name": str(item.name or item.file_name),
            "kind": str(item.kind),
            "selected": str(item.file_name).casefold() == selected.casefold(),
        }
        for item in core.presets.list_preset_manifests(method)
        if not wanted or any(wanted in name.casefold() for name in _names(item))
    ]
    text = "\n".join(f"{'*' if row['selected'] else ' '} {row['file']}" for row in rows) or "Ничего не найдено."
    return CommandResult(text, {"mode": method, "selected": selected, "presets": rows})


def current(core, call: CommandCall) -> CommandResult:
    method = core.preset_method(call.option("--mode"))
    selected = _selected(core, method)
    if not selected:
        raise CommandFailed("Пресет не выбран.")
    return CommandResult(selected, {"mode": method, "preset": selected})


def show(core, call: CommandCall) -> CommandResult:
    method = core.preset_method(call.option("--mode"))
    file_name = str(_find(core, method, call.text).file_name) if call.words else _selected(core, method)
    if not file_name:
        raise CommandFailed("Пресет не выбран.")
    source = core.presets.read_preset_source_by_file_name(method, file_name)
    return CommandResult(str(source), {"mode": method, "preset": file_name, "source": str(source)})


def select(core, call: CommandCall) -> CommandResult:
    method = core.preset_method(call.option("--mode"))
    file_name = call.option("--file")
    if not file_name:
        if not call.words:
            raise CommandFailed("Назовите пресет: preset select <имя>.")
        file_name = str(_find(core, method, call.text).file_name)
    file_name, already = core.presets.choose_preset(method, file_name)
    data = {"mode": method, "preset": file_name, "already": already}
    if already:
        return CommandResult(f"Пресет уже выбран: {file_name}.", data)
    running = core.launch_control.phase() == "running" and method == core.launch_method()
    tail = " Работающий обход переходит на него." if running else ""
    return CommandResult(f"Выбран пресет: {file_name}.{tail}", {**data, "running": running})


_MODE = ("--mode",)
COMMANDS = (
    Command(("preset", "list"), "пресеты текущего режима, * у выбранного", list_presets, usage="[часть имени]", takes_words=True, options=_MODE),
    Command(("preset", "current"), "какой пресет выбран", current, options=_MODE),
    Command(("preset", "show"), "текст пресета (без имени: выбранного)", show, usage="[имя]", takes_words=True, options=_MODE),
    Command(("preset", "select"), "выбрать пресет (--file: точное имя файла)", select, usage="<имя>", takes_words=True,
            options=(*_MODE, "--file"), changes=True, writes=True),
)
