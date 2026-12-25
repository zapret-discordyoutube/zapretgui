"""The files of presets and the ready strategies of a profile."""

from __future__ import annotations

from pathlib import Path

from cli.commands.presets import _find
from cli.commands.profiles import _ONE, _target
from cli.model import EXIT_USAGE, Command, CommandCall, CommandFailed, CommandResult
from cli.names import pick_one

_MODE = ("--mode",)


def _preset(core, call: CommandCall) -> tuple[str, str]:
    """(mode, file name) of the preset named by the free words."""
    if not call.words:
        raise CommandFailed("Назовите пресет, список: preset list.", code=EXIT_USAGE)
    method = core.preset_method(call.option("--mode"))
    return method, str(_find(core, method, call.text).file_name)


def _made(result, fallback: str) -> str:
    return str(getattr(result, "file_name", "") or getattr(result, "actual_file_name", "") or fallback)


def copy_preset(core, call: CommandCall) -> CommandResult:
    method, file_name = _preset(core, call)
    new_name = call.option("--to") or f"{file_name.removesuffix('.txt')} (копия)"
    made = _made(core.presets.duplicate_preset_by_file_name(method, file_name, new_name), new_name)
    return CommandResult(f"Сделана копия: {made}.", {"preset": made})


def rename_preset(core, call: CommandCall) -> CommandResult:
    if not call.option("--to"):
        raise CommandFailed("preset rename <имя> --to НОВОЕ.", code=EXIT_USAGE)
    method, file_name = _preset(core, call)
    made = _made(core.presets.rename_preset_by_file_name(method, file_name, call.option("--to")), call.option("--to"))
    return CommandResult(f"Пресет переименован: {made}.", {"preset": made})


def delete_preset(core, call: CommandCall) -> CommandResult:
    method, file_name = _preset(core, call)
    core.presets.delete_preset_by_file_name(method, file_name)
    return CommandResult(f"Пресет удалён: {file_name}.", {"preset": file_name})


def reset_preset(core, call: CommandCall) -> CommandResult:
    method, file_name = _preset(core, call)
    core.presets.reset_preset_to_builtin_by_file_name(method, file_name)
    return CommandResult(f"Пресет вернулся к исходному виду: {file_name}.", {"preset": file_name})


def import_preset(core, call: CommandCall) -> CommandResult:
    if call.option("--url"):
        return _import_by_link(core, call)
    source = Path(call.option("--from")) if call.option("--from") else None
    if source is None or not source.is_file():
        raise CommandFailed("preset import --from ФАЙЛ (.txt или .zip): файл не найден.", code=EXIT_USAGE)
    method = core.preset_method(call.option("--mode"))
    made = _made(core.presets.import_preset_from_file(method, source, call.text or None), source.name)
    return CommandResult(f"Пресет добавлен: {made}.", {"preset": made})


def _import_by_link(core, call: CommandCall) -> CommandResult:
    """The link is remembered as the source of the preset; ``preset link`` also turns on its updates."""
    from presets.preset_url_import import PresetUrlDownloadError, cleanup_download, download_preset_from_url, validate_preset_import_url

    url = call.option("--url")
    trouble = validate_preset_import_url(url)
    if trouble:
        raise CommandFailed(f"Ссылка не подходит: {trouble}.", code=EXIT_USAGE)
    method = core.preset_method(call.option("--mode"))
    try:
        got = download_preset_from_url(url)
    except PresetUrlDownloadError as exc:
        raise CommandFailed(f"Пресет не скачан: {exc.detail or exc.kind}.") from exc
    try:
        source = Path(got.file_path)
        made = _made(core.presets.import_preset_from_file(method, source, call.text or source.stem), source.name)
    finally:
        cleanup_download(got.file_path)
    if made.casefold().endswith(".txt"):
        core.presets.bind_preset_remote_source(method, made, got.source_url, auto=False)
    return CommandResult(f"Пресет добавлен: {made}.", {"preset": made, "url": got.source_url})


def export_preset(core, call: CommandCall) -> CommandResult:
    if not call.option("--to"):
        raise CommandFailed("preset export <имя> --to ФАЙЛ.", code=EXIT_USAGE)
    method, file_name = _preset(core, call)
    # a preset with lists of its own becomes a .zip: the core says what it really wrote
    written = str(core.presets.export_preset_plain_text(method, file_name, Path(call.option("--to"))).path)
    return CommandResult(f"Пресет сохранён в {written}.", {"preset": file_name, "file": written})


def strategies(core, call: CommandCall) -> CommandResult:
    method = core.preset_method(call.option("--mode"))
    key, name = _target(core, method, call)
    setup = core.profile.get_profile_setup(method, key)
    if setup is None:
        raise CommandFailed(f"Профиль «{name}» не найден.")
    rows = [{"id": entry.strategy_id, "name": entry.name, "selected": entry.strategy_id == setup.item.strategy_id} for entry in setup.strategy_entries.values()]
    text = "\n".join(f"{'*' if row['selected'] else ' '} {row['name']}" for row in rows)
    return CommandResult(text or "Готовых стратегий нет.", {"profile": name, "strategies": rows}, payload=setup)


def set_strategy(core, call: CommandCall) -> CommandResult:
    """``profile strategy YouTube --set "General ALT9"``; the page names the strategy by its id."""
    wanted = call.option("--id") or call.option("--set")
    if not wanted:
        raise CommandFailed("profile strategy <профиль> --set СТРАТЕГИЯ, список: profile strategies <профиль>.", code=EXIT_USAGE)
    method = core.preset_method(call.option("--mode"))
    key, name = _target(core, method, call)
    strategy_id = call.option("--id")
    if not strategy_id:
        setup = core.profile.get_profile_setup(method, key)
        if setup is None:
            raise CommandFailed(f"Профиль «{name}» не найден.")
        entries = setup.strategy_entries.values()
        strategy_id = pick_one(wanted, entries, names=lambda entry: (entry.name, entry.strategy_id, entry.old_name), what="Стратегия").strategy_id
    result = core.profile.apply_strategy_to_profile(method, key, strategy_id)
    data = {"profile": name, "strategy": strategy_id, "status": result.status, "warnings": list(result.blob_warnings)}
    if result.status not in {"applied", "already_applied"}:
        why = {"profile_disabled": "профиль выключен", "custom_profile": "у профиля своя стратегия"}.get(result.message, result.message or result.status)
        raise CommandFailed(f"Стратегия не поставлена: {why}.", data=data, payload=result)
    return CommandResult(f"Профиль «{name}»: стратегия {strategy_id}.", data, payload=result)


COMMANDS = (
    Command(("preset", "copy"), "сделать копию пресета (--to: её имя)", copy_preset, usage="<имя>", takes_words=True, options=(*_MODE, "--to"), changes=True, writes=True),
    Command(("preset", "rename"), "переименовать свой пресет", rename_preset, usage="<имя>", takes_words=True, options=(*_MODE, "--to"), changes=True, writes=True),
    Command(("preset", "delete"), "удалить свой пресет", delete_preset, usage="<имя>", takes_words=True, options=_MODE, changes=True, writes=True),
    Command(("preset", "reset"), "вернуть встроенный пресет к исходному виду", reset_preset, usage="<имя>", takes_words=True, options=_MODE, changes=True, writes=True),
    Command(("preset", "import"), "добавить пресет из файла .txt или .zip или по ссылке", import_preset, usage="[имя]", takes_words=True, options=(*_MODE, "--from", "--url"), changes=True, writes=True),
    Command(("preset", "export"), "сохранить пресет в файл", export_preset, usage="<имя>", takes_words=True, options=(*_MODE, "--to")),
    Command(("profile", "strategies"), "готовые стратегии профиля, * у выбранной", strategies, usage="<профиль>", takes_words=True, options=_ONE),
    Command(("profile", "strategy"), "поставить профилю готовую стратегию", set_strategy, usage="<профиль>", takes_words=True,
            options=(*_ONE, "--set", "--id"), changes=True, writes=True),
)
