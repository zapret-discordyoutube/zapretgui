"""orchestra …: what the orchestrator has learned, and the person's own decisions about sites.

The work is in orchestra.control.OrchestraService. A page calls the same command with the arguments of the service (attachment).
"""

from __future__ import annotations

import time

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


def _act(method: str, usage: str, count: int, done: str, *, refusal: str = "", read=tuple):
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
                args = tuple(read(args))
            except ValueError as exc:
                raise CommandFailed(usage, code=EXIT_USAGE) from exc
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


def _overview_text(row) -> str:
    lines = [
        "Оркестратор работает" if row.running else "Оркестратор не работает",
        f"Сайтов знает: {row.sites}, закреплено стратегий: {row.locked}, из них вами: {row.user_locked}",
        f"С запуска: удач {row.session_successes}, неудач {row.session_failures}, закреплений {row.session_locks}",
    ]
    if row.provider_down_since:
        since = time.strftime("%H:%M", time.localtime(row.provider_down_since))
        lines.append(f"Похоже, проблема у провайдера: с {since} не открываются и сайты, которым обход не нужен")
    return "\n".join([*lines, f"Последняя ошибка: {row.last_error}"] if row.last_error else lines)


def _settings_text(row) -> str:
    programs = {"only": "только для: ", "skip": "для всех, кроме: "}.get(row.programs_mode)
    return "\n".join((
        f"Закреплять после удач: {row.lock_successes}, снимать после неудач: {row.unlock_fails}",
        f"Подробный журнал: {'включён' if row.debug_log else 'выключен'}",
        *((f"Копия прежних знаний: {row.knowledge_copy.text}",) if row.knowledge_copy else ()),
        "Программы: " + (programs + ", ".join(row.programs) if programs else "для всех"),
        "Без обхода, добавили вы: " + (", ".join(row.whitelist_user) or "ничего"),
        "Без обхода всегда: " + ", ".join(row.whitelist_system),
    ))


def _site_text(row) -> str:
    fixed = " · закреплена вами" if row.user_locked else " · закреплена" if row.locked else ""
    banned = f" · запрещено: {', '.join(row.banned)}" if row.banned else ""
    apps = f" · программы: {', '.join(row.apps)}" if row.apps else ""
    return f"{row.host}  {row.pool}  {row.strategy or 'ещё не пробовали'}{fixed}  удач {row.successes}, неудач {row.failures}{banned}{apps}"


def _two_numbers(args) -> tuple[int, int]:
    lock, unlock = (int(arg) for arg in args)
    if not (1 <= lock <= 10 and 1 <= unlock <= 10):
        raise ValueError
    return lock, unlock


def _on_off(args) -> tuple[bool]:
    return ({"on": True, "off": False}[args[0].casefold()],) if args[0].casefold() in {"on", "off"} else _wrong()


def _wrong():
    raise ValueError


def _set_programs(core, call: CommandCall) -> CommandResult:
    """only: the bypass works for these programs; skip: for all but these; off: for all."""
    if call.attachment is not None:
        mode, programs = call.attachment
    else:
        mode, *names = call.words or ("",)
        programs = [name for word in names for name in word.split(",") if name]
        if mode not in {"only", "skip", "off"} or bool(programs) == (mode == "off"):
            raise CommandFailed(f"orchestra programs {_PROGRAMS}.", code=EXIT_USAGE)
    value = _service(core).set_programs(mode, programs)
    return CommandResult("Правило программ записано." + ("" if value else " Подействует при следующем запуске оркестратора."), {"mode": mode, "programs": list(programs)}, payload=value)


def _transfer(method: str, usage: str, told):
    """The knowledge for another computer: a refusal of the server is an answer, not a failure of the program."""

    def _run(core, call: CommandCall) -> CommandResult:
        from orchestra.knowledge_transfer import TransferError

        args = tuple(call.attachment) if call.attachment is not None else call.words
        if call.attachment is None and len(args) != (1 if usage else 0):
            raise CommandFailed(f"orchestra {method.replace('_', '-')} {usage}".rstrip(), code=EXIT_USAGE)
        try:
            value = getattr(_service(core), method)(*args)
        except TransferError as exc:
            if call.from_window:
                raise
            raise CommandFailed(str(exc), data={"reason": exc.reason}) from exc
        return CommandResult(told(value), _plain(value), payload=value)

    return _run


_PROGRAMS = "only|skip ИМЯ.exe,ИМЯ.exe или off"
_RULES = "<удач до закрепления 1-10> <неудач до снятия 1-10>"
_POOL = "<сайт> <пул: tls, quic, udp …> <стратегия>"
# method of the service -> the command (the pages use this table too: orchestra.ui.orchestra_commands)
BY_METHOD = {
    "overview": "orchestra status", "sites": "orchestra sites", "bans": "orchestra bans", "settings": "orchestra settings",
    "pool_strategies": "orchestra strategies", "strategy_stats": "orchestra stats", "logs": "orchestra logs", "log_text": "orchestra log",
    "pin": "orchestra pin", "unpin": "orchestra unpin", "ban": "orchestra ban", "unban": "orchestra unban", "forget": "orchestra forget",
    "clear_learned": "orchestra clear-learned", "clear_bans": "orchestra clear-bans", "whitelist_add": "orchestra skip add",
    "whitelist_remove": "orchestra skip remove", "set_rules": "orchestra rules", "set_programs": "orchestra programs",
    "set_debug_log": "orchestra debug", "set_heavy_direct": "orchestra heavy-direct", "send_knowledge": "orchestra send-knowledge", "receive_knowledge": "orchestra receive-knowledge",
    "bring_back_knowledge": "orchestra bring-back-knowledge",
    "delete_log": "orchestra delete-log", "clear_logs": "orchestra clear-logs",
    "open_logs_folder": "orchestra open-logs",
}


def _strategies(core, call: CommandCall) -> CommandResult:
    args = call.attachment or call.words[:1]
    if not args:
        raise CommandFailed("orchestra strategies <пул: tls, quic, udp …>.", code=EXIT_USAGE)
    value = _service(core).pool_strategies(*args)
    return CommandResult("\n".join(f"{item[0]}  {item[1]}" for item in value), {"strategies": _plain(value)}, payload=value)


def _stats(core, call: CommandCall) -> CommandResult:
    args = tuple(call.attachment or call.words)
    if len(args) != 2:
        raise CommandFailed("orchestra stats <сайт> <пул: tls, quic, udp …>.", code=EXIT_USAGE)
    rows = _service(core).strategy_stats(*args)
    plain = [{"strategy": name, "successes": good, "failures": bad} for name, good, bad in rows]
    return CommandResult("\n".join(f"{name}  удач {good}, неудач {bad}" for name, good, bad in rows) or "Для этого сайта ничего не пробовали.", {"stats": plain}, payload=rows)


def _home(core, call: CommandCall) -> CommandResult:
    """Networks of Russian services go without the bypass: is this address or site one of them."""
    if not call.words:
        raise CommandFailed("orchestra home <сайт или адрес>.", code=EXIT_USAGE)
    rows = [{"address": address, "home": bool(home)} for address, home in _service(core).home_check(call.text)]
    text = "\n".join(f"{row['address']}  {'сеть российского сервиса, без обхода' if row['home'] else 'обычная сеть'}" for row in rows)
    return CommandResult(text or "Адрес не найден.", {"addresses": rows})


def _log(core, call: CommandCall) -> CommandResult:
    name = call.attachment[0] if call.attachment else call.text
    if not name:
        raise CommandFailed("orchestra log <имя>, список: orchestra logs.", code=EXIT_USAGE)
    text = _service(core).log_text(name)
    if not text and not call.from_window:
        raise CommandFailed(f"Журнала «{name}» нет или он пуст.")
    return CommandResult(text, {"name": name, "text": text}, payload=text)


def _command(words: str, summary: str, run, *, usage: str = "", changes: bool = False, hidden: bool = False) -> Command:
    return Command(("orchestra", *words.split()), summary, run, usage=usage, takes_words=True, changes=changes, hidden=hidden)


COMMANDS = (
    _command("status", "оркестратор: сколько сайтов знает и что закреплено", _read("overview", "overview", _overview_text)),
    _command("sites", "сайты и стратегии, которые он для них нашёл", _read("sites", "sites", _site_text), usage="[часть имени]"),
    _command("bans", "какие стратегии запрещены", _read("bans", "bans", _fields), usage="[часть имени]"),
    _command("settings", "правила и список сайтов без обхода", _read("settings", "settings", _settings_text)),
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
    _command("rules", "когда закреплять стратегию и когда снимать", _act("set_rules", f"orchestra rules {_RULES}", 2, "Правила записаны.", read=_two_numbers), usage=_RULES, changes=True),
    _command("programs", "для каких программ работает оркестратор", _set_programs, usage=_PROGRAMS, changes=True),
    _command("debug", "подробный журнал движка", _act("set_debug_log", "orchestra debug on|off", 1, "Записано.", read=_on_off), usage="on|off", changes=True),
    _command("heavy-direct", "большие передачи без обхода — мимо движка", _act("set_heavy_direct", "orchestra heavy-direct on|off", 1, "Записано.", read=_on_off), usage="on|off", changes=True),
    _command("stats", "какие стратегии пробовали для сайта: удачи и неудачи", _stats, usage="<сайт> <пул>"),
    _command("home", "сеть ли это российского сервиса: такие идут без обхода", _home, usage="<сайт или адрес>"),
    _command("logs", "журналы оркестратора", _read("logs", "logs", lambda row: f"{'*' if row.get('is_current') else ' '} {row['id']}  {row['size_str']}")),
    _command("log", "журнал по его имени из orchestra logs", _log, usage="<имя>"),
    _command("open-logs", "папка журналов оркестратора", _act("open_logs_folder", "", 0, "Папка открыта."), changes=True),
    _command("delete-log", "удалить журнал", _act("delete_log", "orchestra delete-log <имя>", 1, "Журнал удалён.", refusal="Такого журнала нет, или он сейчас пишется."), usage="<имя>", changes=True),
    _command("clear-logs", "удалить все журналы оркестратора", _act("clear_logs", "", 0, "Журналы удалены."), changes=True),
    _command("send-knowledge", "передать найденное на другой компьютер: выдаёт код", _transfer("send_knowledge", "", lambda sent: f"Код для другого компьютера: {sent.code}. Сайтов: {sent.sites}, код действует {sent.seconds_left // 60} мин."), changes=True),
    _command("receive-knowledge", "принять найденное на другом компьютере", _transfer("receive_knowledge", "<код>", lambda got: f"Принято сайтов: {got.sites}, новых: {got.added}."), usage="<код>", changes=True),
    _command("bring-back-knowledge", "вернуть знания, какими они были до приёма чужих или до сброса", _act("bring_back_knowledge", "", 0, "Прежние знания возвращены."), changes=True),
)
