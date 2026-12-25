"""hosts list / on / off / clear / check / file / write / unlock / open: the services of the hosts editor."""

from __future__ import annotations

import json
from pathlib import Path

from cli.model import EXIT_USAGE, Command, CommandCall, CommandFailed, CommandResult
from cli.names import pick_one


def _entry(entry) -> dict:
    return {
        "service": entry.name,
        "enabled": bool(entry.current),
        "profile": entry.current,
        "profiles": list(entry.profiles),
        "unavailable": entry.unavailable_reason,
        "no_addresses": bool(entry.idle),
    }


def list_services(core, call: CommandCall) -> CommandResult:
    snapshot = core.hosts.load_page_snapshot()
    wanted = call.text.casefold()
    rows = [_entry(entry) for entry in snapshot.services if not wanted or wanted in entry.name.casefold()]
    lines = [
        ("вкл " if row["enabled"] else "выкл") + f"  {row['service']}" + (f"  [{row['profile']}]" if row["enabled"] else "")
        for row in rows
    ]
    data = {
        "services": rows,
        "dns_profiles": [profile for profile, _label in snapshot.dns_profiles],
        "file": snapshot.hosts_path,
        "readable": snapshot.readable,
        "read_only": snapshot.read_only,
        "adobe_block": snapshot.adobe_active,
        "checked_at": snapshot.addresses_checked_at,
    }
    return CommandResult("\n".join(lines) or "Ничего не найдено.", data, payload=snapshot)


def peek(core, _call: CommandCall) -> CommandResult:
    return CommandResult("", payload=core.hosts.peek_page_snapshot())


def _apply(core, changes: dict, *, adobe: bool | None = None, clear: bool = False, done: str) -> CommandResult:
    result = core.hosts.apply_hosts_changes(changes, adobe, clear=clear)
    data = {"changes": changes, "refused": list(result.refused), "message": result.message}
    if not result.success:
        raise CommandFailed(result.message or "Записать hosts не удалось.", data=data, payload=result)
    text = done if not data["refused"] else f"Записано не всё. {result.message or ', '.join(data['refused'])}"
    return CommandResult(text, data, payload=result)


def _service(core, call: CommandCall):
    if not call.words:
        raise CommandFailed("Назовите сервис, список: hosts list.")
    snapshot = core.hosts.load_page_snapshot()
    return pick_one(call.text, snapshot.services, names=lambda entry: (entry.name,), what="Сервис")


def enable(core, call: CommandCall) -> CommandResult:
    entry = _service(core, call)
    if entry.unavailable_reason:
        raise CommandFailed(f"«{entry.name}» сейчас не включить: {entry.unavailable_reason}")
    asked = call.option("--profile")
    if asked:
        profile = pick_one(asked, entry.profiles, names=lambda item: (item,), what="Профиль DNS")
    elif len(entry.profiles) == 1:
        profile = entry.profiles[0]
    else:
        raise CommandFailed(
            f"У «{entry.name}» несколько профилей, выберите один через --profile: {', '.join(entry.profiles)}",
            data={"candidates": list(entry.profiles)},
        )
    return _apply(core, {entry.name: profile}, done=f"«{entry.name}» включён: {profile}.")


def disable(core, call: CommandCall) -> CommandResult:
    entry = _service(core, call)
    return _apply(core, {entry.name: None}, done=f"«{entry.name}» выключен.")


def use_everywhere(core, call: CommandCall) -> CommandResult:
    """The menu «DNS для всех»: one profile for every service that has it; those without it stay as they are."""
    from hosts.draft import HostsDraft

    snapshot = core.hosts.load_page_snapshot()
    if not call.words:
        raise CommandFailed("hosts all <профиль DNS>, список профилей: hosts list --json.", code=EXIT_USAGE)
    profile = pick_one(call.text, snapshot.dns_profiles, names=lambda item: (item[0], item[1]), what="Профиль DNS")[0]
    draft = HostsDraft(snapshot)
    changed, skipped = draft.set_all_dns(profile)
    if not changed:
        return CommandResult("Менять нечего.", {"profile": profile, "changed": 0, "skipped": skipped})
    done = _apply(core, draft.pending_changes()[0], done=f"Профиль {profile}: сервисов {changed}." + (f" Без него остались: {', '.join(skipped)}." if skipped else ""))
    return CommandResult(done.text, {**done.data, "profile": profile, "changed": changed, "skipped": skipped}, payload=done.payload)


def clear(core, _call: CommandCall) -> CommandResult:
    return _apply(core, {}, clear=True, done="Все сервисы выключены.")


def apply(core, call: CommandCall) -> CommandResult:
    """Several switches at once, as the page gives them: {"service": "profile" or null}."""
    try:
        changes = json.loads(call.option("--changes") or "{}")
    except ValueError as exc:
        raise CommandFailed(f"--changes не JSON: {exc}") from exc
    if not isinstance(changes, dict):
        raise CommandFailed('--changes: нужен объект JSON {"сервис": "профиль" или null}.')
    adobe = {"": None, "on": True, "off": False}.get(call.option("--adobe").lower(), "?")
    if adobe == "?":
        raise CommandFailed("--adobe: on или off.")
    return _apply(core, changes, adobe=adobe, clear=call.has("--clear"), done="Записано в hosts.")


def check(core, call: CommandCall) -> CommandResult:
    if call.option("--services"):
        names = tuple(str(name) for name in json.loads(call.option("--services")))
    elif call.words:
        names = (_service(core, call).name,)
    else:
        names = tuple(entry.name for entry in core.hosts.load_page_snapshot().services if entry.current)
    if not names:
        return CommandResult("Проверять нечего: ни один сервис не включён.", {"services": []})
    result = core.hosts.recheck_applied(names)
    return CommandResult(
        result.message or "Адреса рабочие.", {"services": list(names), "changed": result.changed, "message": result.message}, payload=result
    )


def show_file(core, _call: CommandCall) -> CommandResult:
    result = core.hosts.load_hosts_text()
    data = {"file": result.path, "exists": result.exists, "readable": result.readable, "read_only": result.read_only, "text": result.text}
    return CommandResult(result.text or "Файл hosts пуст или не читается.", data, payload=result)


def _simple(result, done: str) -> CommandResult:
    if not result.success:
        raise CommandFailed(result.message or "Не получилось.", payload=result)
    return CommandResult(done, {"changed": result.changed}, payload=result)


def write_file(core, call: CommandCall) -> CommandResult:
    if call.attachment is not None:
        text = str(call.attachment)
    elif call.option("--from"):
        try:
            text = Path(call.option("--from")).read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            raise CommandFailed(f"Файл не прочитан: {exc}") from exc
    else:
        raise CommandFailed("Назовите файл с новым текстом: hosts write --from ПУТЬ.")
    return _simple(core.hosts.save_hosts_text(text), "Файл hosts записан.")


def spare(_core, call: CommandCall) -> CommandResult:
    from blockcheck.hosts_suggestion import write_working_address

    host, address = call.text, call.option("--address")
    if not host or not address:
        raise CommandFailed("Нужны сайт и его рабочий адрес: hosts spare example.org --address 1.2.3.4.")
    if not write_working_address(host, address, call.option("--closed")):
        raise CommandFailed("Файл hosts не удалось изменить: нужны права администратора.")
    return CommandResult(f"{address} {host}: записано в hosts на сутки, в блок «Запасные адреса».", {"host": host, "address": address})


def unlock(core, _call: CommandCall) -> CommandResult:
    return _simple(core.hosts.restore_hosts_permissions(), "Права на файл hosts восстановлены.")


def open_file(core, _call: CommandCall) -> CommandResult:
    return _simple(core.hosts.open_hosts_file(), "Файл hosts открыт в Блокноте.")


COMMANDS = (
    Command(("hosts", "list"), "сервисы редактора hosts: что включено и каким профилем", list_services, usage="[часть имени]", takes_words=True),
    Command(("hosts", "on"), "включить сервис (--profile: чьи адреса)", enable, usage="<сервис>", takes_words=True, options=("--profile",), changes=True),
    Command(("hosts", "off"), "выключить сервис", disable, usage="<сервис>", takes_words=True, changes=True),
    Command(("hosts", "all"), "один профиль DNS для всех сервисов", use_everywhere, usage="<профиль>", takes_words=True, changes=True),
    Command(("hosts", "clear"), "выключить все сервисы", clear, changes=True),
    Command(("hosts", "apply"), 'несколько сразу: --changes {"сервис": "профиль" или null}', apply,
            flags=("--clear",), options=("--changes", "--adobe"), changes=True),
    Command(("hosts", "check"), "проверить адреса включённых сервисов", check, usage="[сервис]", takes_words=True, options=("--services",), changes=True),
    Command(("hosts", "file"), "текст файла hosts", show_file),
    Command(("hosts", "write"), "записать весь файл hosts из файла", write_file, options=("--from",), changes=True),
    Command(("hosts", "spare"), "запасной адрес сайта на сутки, когда обычный закрыт (--closed: какой закрыт)", spare, usage="<сайт>",
            takes_words=True, options=("--address", "--closed"), changes=True),
    Command(("hosts", "unlock"), "восстановить права на файл hosts", unlock, changes=True),
    Command(("hosts", "open"), "открыть файл hosts в Блокноте", open_file, changes=True),
    Command(("hosts", "peek"), "снимок страницы из памяти", peek, hidden=True),
)
