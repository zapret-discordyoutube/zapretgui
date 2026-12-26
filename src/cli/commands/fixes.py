"""fix …: the repairs the program offers in its notifications, on the control page and in the outcome of BlockCheck."""

from __future__ import annotations

from cli.model import EXIT_USAGE, Command, CommandCall, CommandFailed, CommandResult

# The word a person types -> (the action of winws_runtime.health.windivert_auto_fix, what it does).
DRIVER = {
    "adapters": ("enable_adapters", "включить сетевые адаптеры"),
    "firewall-service": ("enable_bfe", "включить службу фильтрации Windows"),
    "cleanup": ("cleanup_driver", "убрать зависший драйвер WinDivert"),
    "reset-service": ("reset_driver_service", "создать службу WinDivert заново"),
    "blocklist-off": ("driver_blocklist_off", "разрешить драйвер, если его запретила Windows"),
}


def _told(answer, data: dict | None = None) -> CommandResult:
    """(done, text, …) of a repair of the core; the window gets the answer as it is."""
    done, text = bool(answer[0]), str(answer[1] or "")
    if not done:
        raise CommandFailed(text or "Не получилось.", data=data, payload=answer)
    return CommandResult(text or "Готово.", data or {}, payload=answer)


def proxy(_core, _call: CommandCall) -> CommandResult:
    from startup import check_start

    return _told(check_start._disable_proxy())


def network(_core, _call: CommandCall) -> CommandResult:
    from windows_features.internet_cleanup import run_internet_cleanup

    result = run_internet_cleanup()
    text, data = f"{result.title}. {result.content}", {"level": result.level}
    if result.level == "error":
        raise CommandFailed(text, data=data, payload=result)
    return CommandResult(text, data, payload=result)


def driver(core, call: CommandCall) -> CommandResult:
    if call.attachment is not None:
        return _told(core.runtime.execute_windivert_autofix(str(call.attachment)))
    if call.text.casefold() not in DRIVER:
        raise CommandFailed("fix driver <что>:\n" + "\n".join(f"  {name}: {about}" for name, (_action, about) in DRIVER.items()), code=EXIT_USAGE)
    return _told(core.runtime.execute_windivert_autofix(DRIVER[call.text.casefold()][0]))


def foreign_winws(core, call: CommandCall) -> CommandResult:
    """Every copy that is not ours at this moment; the numbers of a notification are only for the journal."""
    return _told(core.runtime.close_foreign_winws(call.text))


def wlanapi(core, _call: CommandCall) -> CommandResult:
    return _told(core.runtime.install_windows_server_wlanapi())


def hosts_lines(_core, call: CommandCall) -> CommandResult:
    from hosts import foreign_blocks

    if call.has("--keep"):
        if call.attachment is None:
            raise CommandFailed("--keep даёт только окно программы.", code=EXIT_USAGE)
        return CommandResult("Строки остаются.", payload=foreign_blocks.keep(str(call.attachment)))
    names = [name for word in call.words for name in word.split(",") if name.strip()]
    if not names:
        names = sorted({sink.name for sink in foreign_blocks.scan()})
        if not names:
            return CommandResult("Чужих строк, которые закрывают заблокированные сайты, в hosts нет.", {"names": []})
    return _told(foreign_blocks.unblock(names), {"names": names})


def youtube_caches(_core, call: CommandCall) -> CommandResult:
    from hosts import youtube_cache_block

    action, *groups = call.words or ("",)
    groups = [item for word in groups for item in word.split(",") if item]
    if action.casefold() == "back":
        return _told(youtube_cache_block.unblock_all())
    if action.casefold() != "close" or not groups:
        raise CommandFailed("fix youtube-caches close <кэши из итога BlockCheck> или back.", code=EXIT_USAGE)
    return _told(youtube_cache_block.block_groups(groups), {"groups": groups})


def files(core, _call: CommandCall) -> CommandResult:
    """Checks every file of the program and brings the damaged ones back."""
    report = core.updater.check_installation_integrity(deep=True)
    data = {"checked": bool(report.checked), "missing": list(report.missing), "corrupted": list(report.corrupted), "repair_started": False}
    if not report.checked:
        raise CommandFailed("Проверить нечем: у этой сборки нет списка файлов.", data=data)
    if report.ok:
        return CommandResult("Все файлы программы на месте.", data)
    outcome = core.updater.repair_installation(report)
    data["repair_started"] = bool(outcome.started)
    if not outcome.started:
        raise CommandFailed(f"Повреждённые файлы есть, починка не началась: {outcome.reason}.", data=data)
    return CommandResult("Повреждённые файлы есть: запущен установщик, программа перезапустится.", data)


# ---- what only a notification of the window can word


def browser(_core, call: CommandCall) -> CommandResult:
    from blockcheck.browser_fixes import run_fix

    outcome = run_fix(call.text)
    if not outcome[0]:
        raise CommandFailed(str(outcome[1]), payload=outcome)
    return CommandResult(str(outcome[1]), payload=outcome)


def conflict(core, call: CommandCall) -> CommandResult:
    """The question «рядом работает другая программа» of a start: close it, go on beside it, or cancel the start."""
    request_id, runtime = int(call.attachment), core.runtime
    answers = {
        "close": lambda: runtime.prepare_launch_conflict_resolution(request_id, close_conflicts=True),
        "ignore": lambda: runtime.prepare_launch_conflict_resolution(request_id, close_conflicts=False),
        "continue": lambda: runtime.continue_start_after_conflict_resolution(request_id),
        "cancel": lambda: runtime.cancel_start_after_conflict_prompt(request_id),
    }
    return CommandResult("", payload=answers[call.text]())


def start_again(core, _call: CommandCall) -> CommandResult:
    return CommandResult("", payload=core.runtime.start(skip_conflict_prompt=True))


def forget_warning(_core, call: CommandCall) -> CommandResult:
    from startup import kaspersky, telega_check

    mute = {"kaspersky": lambda: kaspersky.disable_kaspersky_warning_forever(), "telega": lambda: telega_check.disable_telega_warning_forever()}
    if call.text not in mute:
        raise CommandFailed("fix no-warning kaspersky или telega.", code=EXIT_USAGE)
    if not mute[call.text]():
        raise CommandFailed("Настройка не сохранилась.", payload=False)
    return CommandResult("Предупреждение больше не покажется.", payload=True)


COMMANDS = (
    Command(("fix", "proxy"), "выключить системный прокси Windows", proxy, changes=True),
    Command(("fix", "network"), "сбросить сеть Windows (кэши, Winsock, TCP/IP)", network, changes=True, long=True),
    Command(("fix", "driver"), f"починить WinDivert: {', '.join(DRIVER)}", driver, usage="<что>", takes_words=True, changes=True),
    Command(("fix", "foreign-winws"), "закрыть чужие копии winws и убрать их службы из автозапуска", foreign_winws, takes_words=True, changes=True),
    Command(("fix", "hosts-lines"), "убрать из hosts чужие строки, которые закрывают сайты", hosts_lines, usage="[сайты]",
            takes_words=True, flags=("--keep",), changes=True),
    Command(("fix", "youtube-caches"), "закрыть кэши YouTube у провайдера (close) или вернуть (back)", youtube_caches,
            usage="close <кэши>|back", takes_words=True, changes=True),
    Command(("fix", "wlanapi"), "Windows Server: поставить недостающий компонент", wlanapi, changes=True),
    Command(("fix", "files"), "проверить и вернуть файлы программы", files, changes=True, long=True),
    Command(("fix", "browser"), "переключатель браузера", browser, takes_words=True, changes=True, hidden=True, window_only=True),
    Command(("fix", "conflict"), "ответ на вопрос о чужой программе", conflict, takes_words=True, changes=True, hidden=True, window_only=True),
    Command(("fix", "start-again"), "запуск после закрытия чужой копии", start_again, changes=True, hidden=True, window_only=True),
    Command(("fix", "no-warning"), "не показывать предупреждение", forget_warning, takes_words=True, changes=True, hidden=True),
)
