"""fakes, reports, update: small sections with a few actions each."""

from __future__ import annotations

import threading

from cli.model import EXIT_TIMEOUT, EXIT_USAGE, Command, CommandCall, CommandFailed, CommandResult
from cli.names import pick_one

SEND_TIMEOUT_S = 60.0
_SWITCH = {"on": True, "off": False}


def _on_off(call: CommandCall, usage: str) -> bool:
    if call.text.casefold() not in _SWITCH:
        raise CommandFailed(f"{usage}: on или off.", code=EXIT_USAGE)
    return _SWITCH[call.text.casefold()]


# ---- fakes


def list_fakes(core, call: CommandCall) -> CommandResult:
    from utils.dataclass_json import to_plain

    snapshot = core.fakes.build_snapshot()
    wanted = call.text.casefold()
    rows = [to_plain(row) for row in snapshot.rows if not wanted or wanted in str(row.name).casefold()]
    text = "\n".join(str(row.get("name")) for row in rows) or "Ничего не найдено."
    return CommandResult(text, {"fakes": rows, "error": snapshot.catalog_error}, payload=snapshot)


def add_fake(core, call: CommandCall) -> CommandResult:
    if not call.option("--from") or not call.words:
        raise CommandFailed("fakes add <имя> --from ФАЙЛ.", code=EXIT_USAGE)
    result = core.fakes.import_user_fake(source_path=call.option("--from"), name=call.text, description=call.option("--about"))
    return CommandResult(f"Фейк «{call.text}» добавлен.", {"name": call.text}, payload=result)


def delete_fake(core, call: CommandCall) -> CommandResult:
    name = call.option("--name")
    if not name:
        own = [row for row in core.fakes.build_snapshot().rows if getattr(row, "is_user", False)]
        name = str(pick_one(call.text, own, names=lambda row: (row.name,), what="Свой фейк").name)
    return CommandResult(f"Фейк «{name}» удалён.", {"name": name}, payload=core.fakes.delete_user_fake(name=name))


def open_fakes(core, _call: CommandCall) -> CommandResult:
    core.fakes.open_user_fakes_folder()
    return CommandResult("Папка своих фейков открыта.")


# ---- reports to the developers


def reports_status(core, _call: CommandCall) -> CommandResult:
    enabled, code = bool(core.logs.reports_enabled()), str(core.logs.reports_code() or "")
    return CommandResult(f"Отчёты разработчикам {'включены' if enabled else 'выключены'}, код установки {code}", {"enabled": enabled, "code": code})


def reports_switch(core, call: CommandCall) -> CommandResult:
    enabled = _on_off(call, "reports auto")
    core.logs.set_reports_enabled(enabled)
    return CommandResult(f"Отчёты разработчикам {'включены' if enabled else 'выключены'}.", {"enabled": enabled})


_SENT = {
    "done": "Журнал отправлен.",
    "later": "Сервер не ответил: журнал уйдёт позже сам.",
    "limit": "Сегодня отправлено уже достаточно журналов: попробуйте завтра.",
    "dropped": "Сервер не принял журнал.",
}


def reports_send(core, call: CommandCall) -> CommandResult:
    done = threading.Event()
    box: list[str] = []

    def _on_done(result: str, code: str) -> None:
        box[:] = [str(result), str(code)]
        done.set()

    core.logs.send_log_to_developers(_on_done)
    if not done.wait(SEND_TIMEOUT_S if call.timeout is None else call.timeout):
        raise CommandFailed("Ответа сервера отчётов нет. Журнал уйдёт позже сам.", code=EXIT_TIMEOUT)
    result, code = box
    data = {"result": result, "code": code}
    if result == "dropped":
        raise CommandFailed(_SENT[result], data=data, payload=data)
    return CommandResult(f"{_SENT.get(result, result)} Код установки: {code}.", data, payload=data)


# ---- updates


def update_status(core, _call: CommandCall) -> CommandResult:
    from config.build_info import APP_VERSION

    updater = core.updater
    data = {
        "version": APP_VERSION,
        "auto_update": bool(updater.is_auto_update_enabled()),
        "share_in_home_network": bool(updater.is_share_updates_lan()),
        "share_in_internet": bool(updater.is_share_updates_internet()),
        "skipped_version": str(updater.get_update_skipped_version() or ""),
    }
    return CommandResult(f"Версия {APP_VERSION}, автообновление {'включено' if data['auto_update'] else 'выключено'}", data)


def update_check(core, _call: CommandCall) -> CommandResult:
    from config.build_info import APP_VERSION

    updater = core.updater
    token = updater.begin_update_check(source="cli")
    if token is None:
        raise CommandFailed("Проверка обновлений уже идёт.")
    result: dict = {"error": "проверка прервана"}
    try:
        result = dict(updater.run_startup_update_check() or {})
    finally:
        updater.finish_update_check(result, source="cli", token=token)  # the page shows the same result
    if result.get("error"):
        raise CommandFailed(f"Обновления не проверены: {result['error']}", data=result)
    found = str(result.get("version") or "") if result.get("has_update") else ""
    text = f"Есть новая версия {found}, у вас {APP_VERSION}." if found else f"Новой версии нет, у вас {APP_VERSION}."
    return CommandResult(text, result)


_UPDATE_SWITCHES = {
    "auto": ("set_auto_update_enabled", "автообновление"),
    "share-lan": ("set_share_updates_lan", "раздача обновлений в домашней сети"),
    "share-internet": ("set_share_updates_internet", "раздача обновлений через интернет"),
}


def update_switch(core, call: CommandCall) -> CommandResult:
    if len(call.words) != 2 or call.words[0] not in _UPDATE_SWITCHES:
        raise CommandFailed(f"update set <{'|'.join(_UPDATE_SWITCHES)}> <on|off>.", code=EXIT_USAGE)
    setter, about = _UPDATE_SWITCHES[call.words[0]]
    enabled = _on_off(CommandCall(words=call.words[1:]), f"update set {call.words[0]}")
    getattr(core.updater, setter)(enabled)
    return CommandResult(f"{about}: {'включено' if enabled else 'выключено'}.", {"name": call.words[0], "value": enabled})


def update_skip(core, call: CommandCall) -> CommandResult:
    core.updater.set_update_skipped_version(call.text)
    return CommandResult(f"Версия {call.text} больше не предлагается." if call.text else "Пропуск версии снят.", {"skipped_version": call.text})


def sharing_clear(core, _call: CommandCall) -> CommandResult:
    core.updater.clear_sharing_activity()
    return CommandResult("История раздачи обновлений очищена.")


COMMANDS = (
    Command(("fakes", "list"), "фейки Zapret 2: готовые и свои", list_fakes, usage="[часть имени]", takes_words=True),
    Command(("fakes", "add"), "добавить свой фейк из файла", add_fake, usage="<имя>", takes_words=True, options=("--from", "--about"), changes=True),
    Command(("fakes", "delete"), "удалить свой фейк", delete_fake, usage="<имя>", takes_words=True, options=("--name",), changes=True),
    Command(("fakes", "open"), "открыть папку своих фейков", open_fakes, hidden=True, changes=True),
    Command(("reports", "status"), "отчёты разработчикам: включены ли, код установки", reports_status),
    Command(("reports", "auto"), "включить или выключить отчёты", reports_switch, usage="on|off", takes_words=True, changes=True),
    Command(("reports", "send"), "отправить журнал разработчикам сейчас", reports_send, changes=True),
    Command(("update", "status"), "версия и настройки обновлений", update_status),
    Command(("update", "check"), "есть ли новая версия", update_check),
    Command(("update", "set"), "auto, share-lan или share-internet: on или off", update_switch, usage="<имя> <on|off>", takes_words=True, changes=True),
    Command(("update", "skip"), "не предлагать эту версию (без версии: снять пропуск)", update_skip, usage="[версия]", takes_words=True, changes=True),
    Command(("update", "clear-sharing"), "очистить историю раздачи обновлений", sharing_clear, hidden=True, changes=True),
)
