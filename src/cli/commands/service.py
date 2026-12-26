"""fakes, reports, update, support: small sections with a few actions each."""

from __future__ import annotations

import threading

from cli.model import EXIT_TIMEOUT, EXIT_USAGE, Command, CommandCall, CommandFailed, CommandResult
from cli.names import pick_one

SEND_TIMEOUT_S = 60.0
INSTALL_TIMEOUT_S = 900.0  # tens of megabytes through a slow line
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


def _start_from_page(core, call: CommandCall, busy: str) -> CommandResult:
    """The page has prepared the start itself (its table, its window) and listens to the progress."""
    if not core.in_window_thread(call.attachment):
        raise CommandFailed(busy)
    return CommandResult("Начато.")


def update_check(core, call: CommandCall) -> CommandResult:
    if call.attachment is not None:
        return _start_from_page(core, call, "Проверка обновлений уже идёт.")
    return _check_for_update(core)


def _check_for_update(core) -> CommandResult:
    from config.build_info import APP_VERSION

    updater = core.updater
    token = updater.begin_update_check(source="cli")
    if token is None:
        raise CommandFailed("Проверка обновлений уже идёт.")
    result: dict = {"error": "проверка прервана"}
    try:
        result = dict(updater.run_startup_update_check(asked=True) or {})
    finally:
        updater.finish_update_check(result, source="cli", token=token)  # the page shows the same result
    if result.get("error"):
        raise CommandFailed(f"Обновления не проверены: {result['error']}", data=result)
    found = str(result.get("version") or "") if result.get("has_update") else ""
    text = f"Есть новая версия {found}, у вас {APP_VERSION}." if found else f"Новой версии нет, у вас {APP_VERSION}."
    # the notes of ten past versions are tens of kilobytes that an agent would have to read: they are asked with «update news»
    return CommandResult(text, {name: value for name, value in result.items() if name != "release_history"}, payload=result)


def update_install(core, call: CommandCall) -> CommandResult:
    """Downloads and starts the installer; the program closes and comes back as the new version."""
    if call.attachment is not None:
        return _start_from_page(core, call, "Обновление уже ставится.")
    from updater.runtime_actions import build_update_runtime_actions
    from utils.qt_signal_links import SignalLinks

    links = SignalLinks()
    found = _check_for_update(core)
    version = str(found.data.get("version") or "")
    if not found.data.get("has_update"):
        return CommandResult(found.text, {"installing": False, "version": version})
    done = threading.Event()
    box: list[str] = []

    def _finish(error: str = "") -> None:
        box.append(str(error or ""))
        done.set()

    def _start():
        actions = build_update_runtime_actions(core.runtime, request_exit=core.launch_control.exit_for_update)
        service = core.updater.install_service(actions)
        links.connect(service.launched, _finish)
        links.connect(service.failed, _finish)
        return service.start(version, start_in_tray=call.has("--tray"))

    started = core.in_window_thread(_start)
    try:
        if not started:
            raise CommandFailed("Обновление уже ставится.")
        core.updater.remember_whats_new(version, found.payload.get("release_history") or ())
        if not done.wait(INSTALL_TIMEOUT_S if call.timeout is None else call.timeout):
            raise CommandFailed(f"Версия {version} ещё скачивается. Она поставится сама.", code=EXIT_TIMEOUT, data={"version": version})
    finally:
        core.in_window_thread(links.disconnect_all)
    if box[0]:
        raise CommandFailed(f"Обновление не установлено: {box[0]}", data={"version": version})
    return CommandResult(f"Ставится версия {version}: программа закроется и откроется снова.", {"installing": True, "version": version})


def install_quietly(core, call: CommandCall) -> CommandResult:
    """The version the program installs by itself while nobody is in its window. In words: «update install --tray»."""
    from updater.runtime_actions import build_update_runtime_actions

    version, card = call.text, call.attachment

    def _start() -> bool:
        actions = build_update_runtime_actions(core.runtime, request_exit=core.launch_control.exit_for_update)
        return bool(core.updater.install_service(actions).start(version, splash=card, start_in_tray=True))

    if not core.in_window_thread(_start):
        raise CommandFailed("Обновление уже ставится.")
    found = core.updater.current_update_check_snapshot()
    # an attempt counts: it stops a loop of restarts when the installer fails again and again
    core.updater.note_auto_install_attempt(version)
    core.updater.remember_whats_new(version, tuple(getattr(found, "release_history", ()) or ()))
    return CommandResult(f"Версия {version} ставится сама: программа закроется и откроется в трее.", {"version": version})


def update_news(core, call: CommandCall) -> CommandResult:
    """What changed in this version (or in the named one)."""
    from config.build_info import APP_VERSION
    from utils.dataclass_json import to_plain

    version = call.text or APP_VERSION
    history = tuple(core.updater.load_release_history(version) or ())
    if call.from_window:
        return CommandResult("", payload=history)
    rows = to_plain(history)
    text = "\n\n".join("\n".join(str(value) for value in row.values() if value) if isinstance(row, dict) else str(row) for row in rows)
    return CommandResult(text or "Описание изменений не опубликовано.", {"version": version, "history": rows}, payload=history)


def note_attempt(core, call: CommandCall) -> CommandResult:
    return CommandResult("", payload=core.updater.note_auto_install_attempt(call.text))


def remember_news(core, call: CommandCall) -> CommandResult:
    return CommandResult("", payload=core.updater.remember_whats_new(call.text, call.attachment))


def update_package(_core, call: CommandCall) -> CommandResult:
    """Linux: the package of the release named in the notification goes to the package manager."""
    from updater import package_update

    done, text = package_update.install_found_release(call.text)
    if not done:
        raise CommandFailed(text, payload=(done, text))
    return CommandResult(text, payload=(done, text))


# ---- a request for help


def support_prepare(core, call: CommandCall) -> CommandResult:
    """The archive of the journals and the text of the request. The page «BlockCheck» adds its own report."""
    if call.attachment is not None:
        about, request = call.attachment
        makers = {"logs": core.logs.prepare_support_bundle, "check": core.blockcheck.prepare_support, "find": core.blockcheck.prepare_strategy_scan_support}
        return CommandResult("Обращение подготовлено.", payload=makers[about](**request))
    if call.has("--check"):
        made = core.blockcheck.prepare_support(run_log_file=None, mode_label="последние проверки", extra_domains=[]).result
    else:
        made = core.logs.prepare_support_bundle(current_log_file=core.logs.get_current_log_file(), orchestra_runner=core.orchestra.runner)
    archives = [str(path) for path in made.archive_paths or ([made.zip_path] if made.zip_path else [])]
    if not archives:
        raise CommandFailed("Архив не создан: журналов нет.")
    return CommandResult("\n".join(["Архив для обращения:", *archives]), {"archives": archives, "files": [str(path) for path in made.included_files]})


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


def sharing(core, _call: CommandCall) -> CommandResult:
    """Who takes the updates from this computer and from whom it takes them."""
    from utils.dataclass_json import to_plain
    from zapret_update import share_activity_view as view

    def _words(_key: str, default: str) -> str:
        return default

    snapshot = core.updater.sharing_activity()
    lines = view.status_lines(snapshot, _words)
    if snapshot.get("available"):
        lines += [view.summary_text(snapshot["summary"], _words), *("  ".join(view.row_texts(event, _words)) for event in snapshot["events"])]
    return CommandResult("\n".join(lines), to_plain(snapshot))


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
    Command(("update", "check"), "есть ли новая версия", update_check, changes=True),
    Command(("update", "install"), "поставить новую версию, если она есть: программа перезапустится (--tray: откроется в трее)", update_install,
            takes_words=True, flags=("--tray",), changes=True, long=True),
    Command(("support", "prepare"), "архив журналов для обращения в поддержку: откроет папку и сайт (--check: с отчётами BlockCheck)",
            support_prepare, flags=("--check",), changes=True, long=True),
    Command(("update", "set"), "auto, share-lan или share-internet: on или off", update_switch, usage="<имя> <on|off>", takes_words=True, changes=True),
    Command(("update", "skip"), "не предлагать эту версию (без версии: снять пропуск)", update_skip, usage="[версия]", takes_words=True, changes=True),
    Command(("update", "sharing"), "раздача обновлений: кто брал их у вас и у кого брали вы", sharing),
    Command(("update", "clear-sharing"), "очистить историю раздачи обновлений", sharing_clear, changes=True),
    Command(("update", "news"), "что изменилось в версии (без номера: в этой)", update_news, usage="[версия]", takes_words=True),
    Command(("update", "install-quietly"), "версия, которую программа ставит сама", install_quietly, takes_words=True, hidden=True, window_only=True, changes=True),
    Command(("update", "note-attempt"), "попытка автоустановки", note_attempt, takes_words=True, hidden=True, window_only=True, changes=True),
    Command(("update", "remember-news"), "описание для показа после установки", remember_news, takes_words=True, hidden=True, window_only=True, changes=True),
    Command(("update", "package"), "пакет найденного выпуска", update_package, takes_words=True, hidden=True, window_only=True, changes=True),
)
