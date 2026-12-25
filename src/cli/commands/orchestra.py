"""orchestra …: what the orchestrator has learned, and the person's own decisions about sites.

The work is in orchestra.control.OrchestraService. A page calls the same command with the arguments of the service (attachment).
"""

from __future__ import annotations

from cli.model import EXIT_USAGE, Command, CommandCall, CommandFailed, CommandResult


def _service(core):
    return core.orchestra.service()


def _plain(value):
    from utils.dataclass_json import to_plain

    return to_plain(value)


def _read(method: str, key: str, line):
    """A command that tells: the page takes the object, the console a line per row."""

    def _run(core, call: CommandCall) -> CommandResult:
        value = getattr(_service(core), method)(*(call.attachment or ()))
        if call.from_window:
            return CommandResult("", payload=value)
        wanted = call.text.casefold()
        rows = [row for row in value if not wanted or wanted in line(row).casefold()] if isinstance(value, (list, tuple)) else value
        text = "\n".join(map(line, rows)) if isinstance(rows, (list, tuple)) else line(rows)
        return CommandResult(text or "Ничего нет.", {key: _plain(rows)}, payload=value)

    return _run


def _act(method: str, usage: str, count: int, done: str, *, refusal: str = ""):
    """A command that decides: ``count`` words for the service, the last one may have spaces.

    The service answers "was the engine restarted for this": False means the change waits for the next start. Only where
    ``refusal`` is given does False mean that nothing was changed.
    """

    def _run(core, call: CommandCall) -> CommandResult:
        if call.attachment is not None:
            args = tuple(call.attachment)
        else:
            if len(call.words) < count:
                raise CommandFailed(usage, code=EXIT_USAGE)
            args = (*call.words[: count - 1], " ".join(call.words[count - 1 :])) if count else ()
        try:
            value = getattr(_service(core), method)(*args)
        except ValueError as exc:
            raise exc if call.from_window else CommandFailed(f"Не получилось: {exc}. {usage}") from exc
        if value is False and refusal:
            raise CommandFailed(refusal, payload=value)
        tail = " Подействует при следующем запуске оркестратора." if value is False else ""
        return CommandResult(done + tail, {"args": [str(arg) for arg in args], "applied_now": value is not False}, payload=value)

    return _run


def _fields(row) -> str:
    plain = _plain(row)
    if not isinstance(plain, dict):
        return str(plain)
    return "  ".join(str(value) for value in plain.values() if value not in ("", None, [], {}))


_POOL = "<сайт> <пул: tls, quic, udp …> <стратегия>"
# method of the service -> the command (the pages use this table too: orchestra.ui.orchestra_commands)
BY_METHOD = {
    "overview": "orchestra status", "sites": "orchestra sites", "bans": "orchestra bans", "settings": "orchestra settings",
    "pool_strategies": "orchestra strategies", "strategy_stats": "orchestra stats", "logs": "orchestra logs", "log_text": "orchestra log",
    "pin": "orchestra pin", "unpin": "orchestra unpin", "ban": "orchestra ban", "unban": "orchestra unban", "forget": "orchestra forget",
    "clear_learned": "orchestra clear-learned", "clear_bans": "orchestra clear-bans", "whitelist_add": "orchestra skip add",
    "whitelist_remove": "orchestra skip remove", "set_rules": "orchestra set-rules", "set_programs": "orchestra set-programs",
    "set_debug_log": "orchestra set-debug", "send_knowledge": "orchestra send-knowledge", "receive_knowledge": "orchestra receive-knowledge",
    "delete_log": "orchestra delete-log", "clear_logs": "orchestra clear-logs",
    "open_logs_folder": "orchestra open-logs",
}


def _strategies(core, call: CommandCall) -> CommandResult:
    args = call.attachment or call.words[:1]
    if not args:
        raise CommandFailed("orchestra strategies <пул: tls, quic, udp …>.", code=EXIT_USAGE)
    value = _service(core).pool_strategies(*args)
    return CommandResult("\n".join(f"{item[0]}  {item[1]}" for item in value), {"strategies": _plain(value)}, payload=value)


def _command(words: str, summary: str, run, *, usage: str = "", changes: bool = False, hidden: bool = False) -> Command:
    return Command(("orchestra", *words.split()), summary, run, usage=usage, takes_words=True, changes=changes, hidden=hidden)


COMMANDS = (
    _command("status", "оркестратор: сколько сайтов знает и что закреплено", _read("overview", "overview", _fields)),
    _command("sites", "сайты и стратегии, которые он для них нашёл", _read("sites", "sites", _fields), usage="[часть имени]"),
    _command("bans", "какие стратегии запрещены", _read("bans", "bans", _fields), usage="[часть имени]"),
    _command("settings", "правила и список сайтов без обхода", _read("settings", "settings", _fields)),
    _command("strategies", "стратегии пула", _strategies, usage="<пул>"),
    _command("pin", "закрепить стратегию за сайтом", _act("pin", f"orchestra pin {_POOL}", 3, "Стратегия закреплена."), usage=_POOL, changes=True),
    _command("unpin", "снять закрепление", _act("unpin", "orchestra unpin <сайт> <пул>", 2, "Закрепление снято."), usage="<сайт> <пул>", changes=True),
    _command("ban", "запретить стратегию для сайта", _act("ban", f"orchestra ban {_POOL}", 3, "Стратегия запрещена."), usage=_POOL, changes=True),
    _command("unban", "снять запрет", _act("unban", f"orchestra unban {_POOL}", 3, "Запрет снят."), usage=_POOL, changes=True),
    _command("forget", "забыть найденное для сайта", _act("forget", "orchestra forget <сайт> <пул>", 2, "Забыто."), usage="<сайт> <пул>", changes=True),
    _command("skip add", "сайт всегда без обхода", _act("whitelist_add", "orchestra skip add <сайт>", 1, "Сайт добавлен.", refusal="Сайт не добавлен: он уже в списке или это не имя сайта."), usage="<сайт>", changes=True),
    _command("skip remove", "вернуть сайту обход", _act("whitelist_remove", "orchestra skip remove <сайт>", 1, "Сайт убран.", refusal="Сайт не убран: в вашем списке его нет."), usage="<сайт>", changes=True),
    _command("clear-learned", "забыть всё найденное", _act("clear_learned", "", 0, "Всё найденное забыто."), changes=True),
    _command("clear-bans", "снять все запреты", _act("clear_bans", "", 0, "Запреты сняты."), changes=True),
    # for the pages only
    _command("stats", "удачи стратегий", _read("strategy_stats", "stats", _fields), hidden=True),
    _command("logs", "журналы", _read("logs", "logs", _fields), hidden=True),
    _command("log", "журнал", _read("log_text", "text", str), hidden=True),
    _command("set-rules", "правила", _act("set_rules", "", 2, ""), hidden=True, changes=True),
    _command("set-programs", "программы", _act("set_programs", "", 2, ""), hidden=True, changes=True),
    _command("set-debug", "подробный журнал", _act("set_debug_log", "", 1, ""), hidden=True, changes=True),
    _command("send-knowledge", "передать знания", _act("send_knowledge", "", 0, ""), hidden=True, changes=True),
    _command("receive-knowledge", "принять знания", _act("receive_knowledge", "", 1, ""), hidden=True, changes=True),
    _command("delete-log", "удалить журнал", _act("delete_log", "", 1, ""), hidden=True, changes=True),
    _command("open-logs", "папка журналов оркестратора", _act("open_logs_folder", "", 0, "Папка открыта."), changes=True),
    _command("clear-logs", "удалить журналы", _act("clear_logs", "", 0, ""), hidden=True, changes=True),
)
