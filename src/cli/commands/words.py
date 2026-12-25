"""Presets and profiles in words: what a page does with a form, an editor or a drag (cli.commands.edits), said in one line."""

from __future__ import annotations

from pathlib import Path

from cli.commands.files import _made, _preset
from cli.commands.profiles import _ONE, _gone, _target
from cli.model import EXIT_USAGE, Command, CommandCall, CommandFailed, CommandResult
from cli.names import pick_one

_MODE = ("--mode",)
MARKS = {"works": {"rating": "work"}, "fails": {"rating": "notwork"}, "favorite": {"favorite": True}, "clear": {"clear": True}}
_SWITCH = {"on": True, "off": False}


def _file_text(call: CommandCall, usage: str) -> str:
    path = Path(call.option("--from")) if call.option("--from") else None
    if path is None or not path.is_file():
        raise CommandFailed(f"{usage} --from ФАЙЛ: файл не найден.", code=EXIT_USAGE)
    try:
        return path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise CommandFailed("Файл должен быть в кодировке UTF-8.", code=EXIT_USAGE) from exc


def _setup(core, call: CommandCall):
    """(mode, key, name, payload) of one profile of the preset."""
    method = core.preset_method(call.option("--mode"))
    key, name = _target(core, method, call)
    payload = core.profile.get_profile_setup(method, key)
    if payload is None:
        raise _gone(name)
    return method, key, name, payload


def _core_said(action):
    """A refusal of the core is an answer for a person here, not a failure of the program."""
    try:
        return action()
    except ValueError as exc:
        raise CommandFailed(str(exc)) from exc


# ---- profiles


def show_profile(core, call: CommandCall) -> CommandResult:
    method, key, name, payload = _setup(core, call)
    data = {
        "mode": method, "profile": name, "key": key, "enabled": bool(payload.item.enabled), "strategy": payload.item.strategy_id,
        "filter_kind": payload.editable_filter_kind, "filter_value": payload.editable_filter_value,
        "in_range": payload.in_range, "out_range": payload.out_range,
        "programs": list(payload.programs), "programs_negated": bool(payload.programs_negated), "text": payload.raw_profile_text,
    }
    return CommandResult(payload.raw_profile_text, data)


def write_profile(core, call: CommandCall) -> CommandResult:
    text = _file_text(call, "profile write <имя>")
    method, key, name, _payload = _setup(core, call)
    result = _core_said(lambda: core.profile.update_profile_raw_text(method, key, text))
    if not result:
        raise _gone(name)
    return CommandResult(f"Текст профиля «{name}» записан.", {"profile": name, "key": str(result[1])})


def set_profile(core, call: CommandCall) -> CommandResult:
    """What is not named stays as it is."""
    asked = {name: call.option(name) for name in ("--filter-kind", "--filter-value", "--in-range", "--out-range", "--programs") if call.option(name)}
    if not asked:
        raise CommandFailed("profile set <имя> и что изменить: --in-range, --out-range, --filter-kind, --filter-value, --programs.", code=EXIT_USAGE)
    method, key, name, payload = _setup(core, call)
    programs = asked.get("--programs")
    negated = bool(programs) and programs.startswith("!")
    result = _core_said(lambda: core.profile.update_winws2_profile_settings(
        method, key,
        filter_kind=asked.get("--filter-kind", payload.editable_filter_kind),
        filter_value=asked.get("--filter-value", payload.editable_filter_value),
        in_range=asked.get("--in-range", payload.in_range),
        out_range=asked.get("--out-range", payload.out_range),
        programs=None if programs is None else "" if programs == "off" else programs.lstrip("!"),
        programs_negated=negated,
    ))
    if not result:
        raise CommandFailed(f"Профиль «{name}» не изменён: такие значения ему не подходят.")
    return CommandResult(f"Профиль «{name}» изменён.", {"profile": name, "key": str(result[1])})


def _entries(text: str) -> list[str]:
    return [line.strip() for line in text.replace(",", "\n").splitlines() if line.strip()]


def profile_sites(core, call: CommandCall) -> CommandResult:
    """The person's own part of the list of the profile; the built-in part cannot be edited."""
    from lists.core.layered_files import SAFE_HOSTLIST_PLACEHOLDER  # stands in an empty list: to the engine «empty» means every site

    method, key, name, _payload = _setup(core, call)
    state = core.profile.get_profile_list_file_editor_state(method, key)
    if state is None:
        raise _gone(name)
    own = "" if str(state.user_text or "").strip() == SAFE_HOSTLIST_PLACEHOLDER else str(state.user_text or "")
    add, remove = _entries(call.option("--add")), {item.casefold() for item in _entries(call.option("--remove"))}
    replace = bool(call.option("--from"))
    if add or remove or replace:
        if not state.editable:
            raise CommandFailed(state.error_text or f"У профиля «{name}» нет списка, который можно править.")
        lines = (_file_text(call, "profile sites <имя>") if replace else own).splitlines()
        known = {line.strip().casefold() for line in lines}
        absent = sorted(remove - known)
        if absent:
            raise CommandFailed(f"В вашей части списка нет: {', '.join(absent)}.", data={"profile": name, "absent": absent})
        lines = [line for line in lines if line.strip().casefold() not in remove]
        lines += [item for item in dict.fromkeys(add) if item.casefold() not in known]
        text = "\n".join(lines) + ("\n" if lines else "")
        saved = _core_said(lambda: core.profile.save_profile_list_file_text(method, key, text))
        own = str(saved.user_text if saved is not None else text)
        own = "" if own.strip() == SAFE_HOSTLIST_PLACEHOLDER else own
    data = {
        "profile": name, "kind": state.kind, "file": state.user_display_path or state.display_path, "editable": bool(state.editable),
        "own": [line for line in own.splitlines() if line.strip()], "built_in": int(state.base_entries_count),
    }
    if add or remove or replace:
        return CommandResult(f"Список профиля «{name}» записан, своих строк: {len(data['own'])}.", data)
    head = f"{data['file']}: встроенных строк {data['built_in']}, своих {len(data['own'])}"
    return CommandResult("\n".join([head, *data["own"]]) if state.kind else f"У профиля «{name}» нет списка.", data)


def move_profile(core, call: CommandCall) -> CommandResult:
    """The order in the preset is what the engine follows: the first profile that fits takes the connection."""
    before, after, to_end = call.option("--before"), call.option("--after"), call.has("--to-end")
    if sum(map(bool, (before, after, to_end))) != 1:
        raise CommandFailed("profile move <имя> --before ДРУГОЙ, --after ДРУГОЙ или --to-end.", code=EXIT_USAGE)
    method = core.preset_method(call.option("--mode"))
    key, name = _target(core, method, call)
    if to_end:
        moved = core.profile.move_preset_profile_to_end(method, key)
    else:
        other, _name = _target(core, method, CommandCall(words=(before or after,)))
        moved = (core.profile.move_preset_profile_before if before else core.profile.move_preset_profile_after)(method, key, other)
    if not moved:
        raise CommandFailed(f"Профиль «{name}» остался на месте.")
    return CommandResult(f"Профиль «{name}» переставлен.", {"profile": name, "key": str(moved)})


def _own(core, call: CommandCall):
    method = core.preset_method(call.option("--mode"))
    items = [item for item in core.profile.list_profiles(method).items if item.user_profile_id]
    return pick_one(call.text, items, names=lambda item: (item.display_name, item.profile_name), what="Свой профиль")


def new_profile(core, call: CommandCall) -> CommandResult:
    protocol, ports = call.option("--protocol").lower() or "tcp", call.option("--ports") or "443"
    if not call.words:
        raise CommandFailed("profile new <имя> --protocol tcp|udp --ports 443.", code=EXIT_USAGE)
    made = _core_said(lambda: core.profile.create_user_profile(name=call.text, protocol=protocol, ports=ports))
    return CommandResult(f"Профиль «{call.text}» создан. Добавить в пресет: profile on {call.text}.", {"profile": call.text, "id": str(made)})


def change_profile(core, call: CommandCall) -> CommandResult:
    item = _own(core, call)
    asked = {"name": call.option("--to"), "protocol": call.option("--protocol").lower(), "ports": call.option("--ports")}
    if not all(asked.values()):
        raise CommandFailed("profile change <имя> --to ИМЯ --protocol tcp|udp --ports ПОРТЫ: нужны все три.", code=EXIT_USAGE)
    count = _core_said(lambda: core.profile.update_user_profile(item.user_profile_id, **asked))
    return CommandResult(f"Профиль «{item.display_name}» изменён.", {"profile": asked["name"], "presets_changed": int(count)})


def forget_profile(core, call: CommandCall) -> CommandResult:
    item = _own(core, call)
    count = _core_said(lambda: core.profile.delete_user_profile(item.user_profile_id))
    return CommandResult(f"Свой профиль «{item.display_name}» удалён.", {"profile": item.display_name, "presets_changed": int(count)})


def mark_strategy(core, call: CommandCall) -> CommandResult:
    wanted = call.option("--as").casefold()
    if wanted not in MARKS or not call.option("--strategy"):
        raise CommandFailed(f"profile mark <профиль> --strategy СТРАТЕГИЯ --as {'|'.join(MARKS)}.", code=EXIT_USAGE)
    method, key, name, payload = _setup(core, call)
    entries = payload.strategy_entries.values()
    entry = pick_one(call.option("--strategy"), entries, names=lambda item: (item.name, item.strategy_id, item.old_name), what="Стратегия")
    core.profile.set_strategy_state(method, key, entry.strategy_id, **MARKS[wanted])
    return CommandResult(f"Отметка «{wanted}» у стратегии {entry.name}.", {"profile": name, "strategy": entry.strategy_id, "mark": wanted})


# ---- presets


def new_preset(core, call: CommandCall) -> CommandResult:
    if not call.words:
        raise CommandFailed("preset new <имя> [--empty].", code=EXIT_USAGE)
    method = core.preset_method(call.option("--mode"))
    made = _made(core.presets.create_preset(method, call.text, from_current=not call.has("--empty")), call.text)
    return CommandResult(f"Создан пресет: {made}.", {"preset": made})


def download_preset(_core, call: CommandCall) -> CommandResult:
    """The window asks where to put the file afterwards; from outside: preset import --url."""
    from presets.preset_url_import import download_preset_from_url

    url, cancelled = call.attachment
    return CommandResult("", payload=download_preset_from_url(url, cancel_cb=cancelled))


def write_preset(core, call: CommandCall) -> CommandResult:
    text = _file_text(call, "preset write <имя>")
    method, file_name = _preset(core, call)
    from presets.preset_text_ops import validate_preset_source_text
    from settings.mode import ENGINE_BY_LAUNCH_METHOD

    trouble = validate_preset_source_text(text, engine=ENGINE_BY_LAUNCH_METHOD[method])
    if trouble:
        raise CommandFailed(f"Файл не похож на пресет: {trouble}")
    made = _made(core.presets.save_preset_source_by_file_name(method, file_name, text, content_change_kind="editor_save"), file_name)
    return CommandResult(f"Текст пресета записан: {made}.", {"preset": made})


def check_preset(core, call: CommandCall) -> CommandResult:
    """The marks of the editor: wrong options, unknown fakes, lists and files that are not there."""
    from config.runtime_layout import APPLICATION_PATHS
    from fakes.public import load_effective_fakes_catalog
    from presets.preset_text_ops import validate_preset_source_text
    from profile.winws2_language import LanguageContext, collect_winws2_file_facts, diagnose_winws2_text
    from settings.mode import ENGINE_BY_LAUNCH_METHOD, ZAPRET2_MODE

    method = core.preset_method(call.option("--mode"))
    if call.option("--from"):
        text, name = _file_text(call, "preset check"), call.option("--from")
    else:
        name = _preset(core, call)[1] if call.words else str(core.presets.get_selected_source_preset_file_name(method) or "")
        text = str(core.presets.read_preset_source_by_file_name(method, name))
    trouble = validate_preset_source_text(text, engine=ENGINE_BY_LAUNCH_METHOD[method])
    rows = [{"line": 0, "severity": "error", "message": trouble}] if trouble else []
    if method == ZAPRET2_MODE:  # the editor knows the language of winws2 only
        fakes = {key: str(entry.blob_value()) for key, entry in load_effective_fakes_catalog().entries.items()}
        context = LanguageContext(fake_values=fakes, file_facts=collect_winws2_file_facts(text, str(APPLICATION_PATHS.root)), preset_text=text)
        rows += [{"line": item.line + 1, "severity": item.severity, "message": item.message} for item in diagnose_winws2_text(text, context=context)]
    data = {"preset": name, "problems": rows}
    if any(row["severity"] == "error" for row in rows):
        raise CommandFailed("\n".join(f"строка {row['line']}: {row['message']}" for row in rows), data=data)
    return CommandResult("\n".join(f"строка {row['line']}: {row['message']}" for row in rows) or f"Ошибок в тексте нет: {name}.", data)


def reset_all(core, call: CommandCall) -> CommandResult:
    if not call.has("--yes"):
        raise CommandFailed("Все встроенные пресеты вернутся к исходному виду, ваши правки в них пропадут. Подтвердите: --yes.", code=EXIT_USAGE)
    done, total, failed = core.presets.reset_all_presets_to_builtin(core.preset_method(call.option("--mode")))
    data = {"reset": int(done or 0), "total": int(total or 0), "failed": [str(item) for item in failed or ()]}
    if data["failed"]:
        raise CommandFailed(f"Сброшено {data['reset']} из {data['total']}, с ошибками: {len(data['failed'])}.", data=data)
    return CommandResult(f"Сброшено пресетов: {data['reset']}.", data)


def preset_options(core, call: CommandCall) -> CommandResult:
    """The two switches of the control page that live in the text of the preset."""
    method = core.preset_method(call.option("--mode"))
    options = {
        "wssize": (core.profile.get_wssize_enabled, core.profile.set_wssize_enabled),
        "debug-log": (core.profile.get_debug_log_enabled, core.profile.set_debug_log_enabled),
    }
    if call.words:
        name, value = (*call.words, "", "")[:2]
        if len(call.words) != 2 or name not in options or value.casefold() not in _SWITCH:
            raise CommandFailed(f"preset options {'|'.join(options)} on|off.", code=EXIT_USAGE)
        options[name][1](_SWITCH[value.casefold()], launch_method=method)
    data = {name: bool(read(method)) for name, (read, _write) in options.items()}
    return CommandResult("\n".join(f"{name}  {'on' if value else 'off'}" for name, value in data.items()), {"options": data})


def preset_programs(core, call: CommandCall) -> CommandResult:
    from profile.program_lists import PRESET_RULE_OFF, PRESET_RULE_ONLY, PRESET_RULE_SKIP, normalize_programs

    method = core.preset_method(call.option("--mode"))
    words = {"off": PRESET_RULE_OFF, "only": PRESET_RULE_ONLY, "skip": PRESET_RULE_SKIP}
    if call.words:
        mode, *names = call.words
        programs = normalize_programs(",".join(names).split(",")) if names else ()
        if mode not in words or bool(programs) == (mode == "off"):
            raise CommandFailed("preset programs only|skip ИМЯ.exe,ИМЯ.exe или off.", code=EXIT_USAGE)
        _core_said(lambda: core.profile.set_preset_program_rule(method, words[mode], programs))
    rule = core.profile.get_preset_program_rule(method)
    shown = next((word for word, value in words.items() if value == rule.mode), str(rule.mode))
    data = {"rule": shown, "programs": list(rule.programs)}
    return CommandResult(f"Правило программ: {shown} {', '.join(data['programs'])}".rstrip(), data)


def _linked(core, call: CommandCall):
    method, file_name = _preset(core, call)
    return method, file_name, dict(core.presets.get_preset_remote_bindings(method).get(file_name) or {})


def link_preset(core, call: CommandCall) -> CommandResult:
    if not call.option("--url"):
        raise CommandFailed("preset link <имя> --url https://….", code=EXIT_USAGE)
    method, file_name = _preset(core, call)
    if not core.presets.bind_preset_remote_source(method, file_name, call.option("--url"), auto=True):
        raise CommandFailed("Ссылка не принята: нужен адрес https на файл .txt.")
    return CommandResult(f"Пресет {file_name} будет обновляться по ссылке.", {"preset": file_name, "url": call.option("--url")})


def unlink_preset(core, call: CommandCall) -> CommandResult:
    method, file_name = _preset(core, call)
    if not core.presets.unbind_preset_remote_source(method, file_name):
        raise CommandFailed("Пресет не привязан к ссылке.")
    return CommandResult(f"Пресет {file_name} больше не обновляется по ссылке.", {"preset": file_name})


def sync_preset(core, call: CommandCall) -> CommandResult:
    from presets.remote_sync import STATUS_NOT_MODIFIED, STATUS_UNCHANGED, STATUS_UPDATED

    method, file_name, link = _linked(core, call)
    if not link:
        raise CommandFailed("Пресет не привязан к ссылке: preset link <имя> --url ….")
    outcome = core.presets.sync_remote_preset(method, file_name, force=call.has("--force"))
    data = {"preset": file_name, "status": str(outcome.status), "detail": str(outcome.detail or "")}
    words = {STATUS_UPDATED: "обновлён", STATUS_UNCHANGED: "уже свежий", STATUS_NOT_MODIFIED: "уже свежий"}
    if outcome.status not in words:
        raise CommandFailed(f"Пресет не обновлён: {data['detail'] or data['status']}.", data=data, payload=outcome)
    return CommandResult(f"Пресет {file_name}: {words[outcome.status]}.", data, payload=outcome)


def _in_list(action: str, done: str):
    def _run(core, call: CommandCall) -> CommandResult:
        from settings.mode import ENGINE_BY_LAUNCH_METHOD

        method, file_name = _preset(core, call)
        args: tuple = ()
        if action == "rate":
            word = call.option("--stars")
            if not (word.isascii() and word.isdigit() and int(word) <= 10):
                raise CommandFailed("preset rate <имя> --stars 0-10.", code=EXIT_USAGE)
            args = (int(word),)
        result = core.presets.run_list_action(action, ENGINE_BY_LAUNCH_METHOD[method], file_name, *args, display_name=file_name.removesuffix(".txt"))
        return CommandResult(f"{done}: {file_name}.", {"preset": file_name, "result": result if isinstance(result, bool | int) else None})

    return _run


def _command(words: str, summary: str, run, *, usage: str = "<имя>", options=(), flags=(), changes: bool = True) -> Command:
    return Command(tuple(words.split()), summary, run, usage=usage, takes_words=True, options=tuple(options), flags=tuple(flags), changes=changes, writes=changes)


COMMANDS = (
    _command("profile show", "текст профиля и его настройки", show_profile, options=_ONE, changes=False),
    _command("profile write", "записать текст профиля из файла", write_profile, options=(*_ONE, "--from")),
    _command("profile set", "фильтр, диапазоны и программы профиля (--programs off: все; !имя.exe: все, кроме)", set_profile,
             options=(*_ONE, "--filter-kind", "--filter-value", "--in-range", "--out-range", "--programs")),
    _command("profile sites", "сайты профиля: показать, добавить (--add a.com,b.com), убрать (--remove)", profile_sites,
             options=(*_ONE, "--add", "--remove", "--from")),
    _command("profile move", "место профиля в пресете", move_profile, options=(*_ONE, "--before", "--after"), flags=("--to-end",)),
    _command("profile new", "создать свой профиль", new_profile, options=("--protocol", "--ports")),
    _command("profile change", "изменить свой профиль", change_profile, options=(*_MODE, "--to", "--protocol", "--ports")),
    _command("profile forget", "удалить свой профиль совсем, из всех пресетов", forget_profile, options=_MODE),
    _command("profile mark", f"отметить стратегию: {', '.join(MARKS)}", mark_strategy, options=(*_ONE, "--strategy", "--as")),
    _command("preset new", "создать пресет из выбранного (--empty: пустой)", new_preset, options=_MODE, flags=("--empty",)),
    Command(("preset", "download"), "скачать пресет по ссылке", download_preset, changes=True, hidden=True, window_only=True),
    _command("preset write", "записать текст пресета из файла", write_preset, options=(*_MODE, "--from")),
    _command("preset check", "ошибки в тексте пресета (--from: в файле, до записи)", check_preset, usage="[имя]", options=(*_MODE, "--from"), changes=False),
    _command("preset reset-all", "вернуть все встроенные пресеты к исходному виду", reset_all, usage="", options=_MODE, flags=("--yes",)),
    _command("preset options", "переключатели пресета: wssize и debug-log", preset_options, usage="[имя on|off]", options=_MODE),
    _command("preset programs", "для каких программ работает пресет", preset_programs, usage="[only|skip программы | off]", options=_MODE),
    _command("preset link", "обновлять пресет по ссылке", link_preset, options=(*_MODE, "--url")),
    _command("preset unlink", "больше не обновлять по ссылке", unlink_preset, options=_MODE),
    _command("preset sync", "обновить пресет по его ссылке сейчас", sync_preset, options=_MODE, flags=("--force",)),
    _command("preset pin", "закрепить пресет вверху списка или открепить", _in_list("pin", "Закрепление переключено"), options=_MODE),
    _command("preset rate", "оценка пресета", _in_list("rate", "Оценка записана"), options=(*_MODE, "--stars")),
)
