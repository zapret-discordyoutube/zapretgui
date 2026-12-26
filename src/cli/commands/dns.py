"""dns status / list / set / auto / doh / flush / speed / own / check: the DNS page and its three checks."""

from __future__ import annotations

import threading
from contextlib import contextmanager, nullcontext

from cli.model import EXIT_USAGE, Command, CommandCall, CommandFailed, CommandResult
from cli.names import pick_one


def _providers(state) -> dict:
    """{name: data} of the servers of the program and the person's own ones."""
    from dns.custom_servers import build_dns_providers_with_custom
    from dns.dns_providers import DNS_PROVIDERS

    groups = build_dns_providers_with_custom(DNS_PROVIDERS, state.custom_servers)
    return {name: {**data, "group": group} for group, servers in groups.items() for name, data in servers.items()}


def _active(state) -> list:
    return [item for item in state.adapters if item.internet] or [item for item in state.adapters if item.connected]


def _chosen_adapters(state, call: CommandCall) -> list:
    asked = call.option("--adapter")
    if asked:
        return [pick_one(asked, state.adapters, names=lambda item: (item.name, item.description, item.guid), what="Адаптер")]
    found = _active(state)
    if not found:
        raise CommandFailed("Нет подключённых адаптеров: DNS ставить некуда.")
    return found


def _current(state, adapters) -> dict:
    from dns.page_plans import build_current_dns_plan
    from dns.custom_servers import build_dns_providers_with_custom
    from dns.dns_providers import DNS_PROVIDERS

    plan = build_current_dns_plan(
        adapters=adapters,
        providers=build_dns_providers_with_custom(DNS_PROVIDERS, state.custom_servers),
        local_proxy_mode=state.local_proxy_mode,
        local_proxy_server=state.local_proxy_server,
    )
    return {"kind": plan.kind, "server": plan.provider, "ipv4": list(plan.ipv4), "ipv6": list(plan.ipv6)}


def status(core, _call: CommandCall) -> CommandResult:
    state = core.dns.load_page_state()
    adapters = [
        {
            "name": item.name,
            "internet": item.internet,
            "connected": item.connected,
            "automatic": item.is_automatic,
            "ipv4": list(item.static_ipv4 or item.auto_ipv4),
            "ipv6": list(item.static_ipv6 or item.auto_ipv6),
        }
        for item in state.adapters
    ]
    current = _current(state, _active(state))
    names = {"auto": "автоматически", "provider": str(current["server"]), "custom": "свои адреса", "mixed": "разный на адаптерах", "none": "нет подключённых адаптеров"}
    lines = [f"DNS: {names.get(current['kind'], current['kind'])}", f"Шифрование (DoH): {'включено' if state.doh_enabled else 'выключено'}"]
    lines += [f"  {item['name']}: {', '.join(item['ipv4']) or 'нет'}" + (" (автоматически)" if item["automatic"] else "") for item in adapters if item["connected"]]
    if state.spare_server:
        lines.append(f"Zapret DNS не отвечает: программа временно поставила вместо него {_spare_name(state.spare_server)} и вернёт его сама")
    data = {"spare": {"enabled": state.spare_enabled, "server": state.spare_server, "since": state.spare_since},
            "current": current, "doh_enabled": state.doh_enabled, "ipv6_available": state.ipv6_available, "adapters": adapters}
    return CommandResult("\n".join(lines), data, payload=state)


def list_servers(core, call: CommandCall) -> CommandResult:
    wanted = call.text.casefold()
    rows = [
        {
            "server": name, "group": data["group"], "about": str(data.get("desc") or ""), "ipv4": list(data.get("ipv4") or ()),
            "ipv6": list(data.get("ipv6") or ()), "doh": str(data.get("doh") or ""),
        }
        for name, data in _providers(core.dns.load_page_state()).items()
        if not wanted or wanted in name.casefold()
    ]
    text = "\n".join(f"{row['server']}  ({row['group']})  {', '.join(row['ipv4'])}" for row in rows)
    return CommandResult(text or "Ничего не найдено.", {"servers": rows})


def _outcome(result: dict, *, name: str) -> CommandResult:
    """The words come from the plan the page shows too."""
    plan = result.get("plan")
    if plan is None:
        return CommandResult(f"Записано: {name}.", {"server": name}, payload=result)
    message = str(getattr(plan, "log_message", "") or "")
    changed = int(getattr(plan, "success_count", 0) or 0)
    data = {"server": name, "adapters": int(getattr(plan, "adapter_count", 0) or 0), "changed": changed, "message": message}
    if not getattr(plan, "valid", True) or (data["adapters"] and not changed):
        raise CommandFailed(message or "DNS не применён.", data=data, payload=result)
    return CommandResult(message or f"DNS поставлен: {name}.", data, payload=result)


def set_server(core, call: CommandCall) -> CommandResult:
    if call.attachment is not None:  # the tile of the page: everything is known already
        request = dict(call.attachment)
        return _outcome(core.dns.apply_choice(**request), name=str(request.get("name") or request.get("action")))
    from dns import doh_switch

    if not call.words:
        raise CommandFailed("Назовите сервер, список: dns list.", code=EXIT_USAGE)
    state = core.dns.load_page_state()
    servers = _providers(state)
    name = pick_one(call.text, servers, names=lambda item: (item,), what="Сервер")
    data = servers[name]
    if data.get("confirm_joke") and not call.has("--yes"):
        raise CommandFailed(f"«{name}» — государственный сервер, программа его не советует. Если он нужен, добавьте --yes.")
    switch = {"doh_supported": state.doh_supported, "doh_enabled": state.doh_enabled}
    if doh_switch.refusal(data, **switch):
        raise CommandFailed(f"«{name}» работает только с шифрованием, а его здесь включить нельзя или оно выключено (dns doh on). DNS не изменён.")
    request = {
        "action": "provider",
        "adapters": [item.guid for item in _chosen_adapters(state, call)],
        "name": name,
        "data": {key: value for key, value in data.items() if key != "group"},
        "ipv6_available": state.ipv6_available,
        "proxy_mode": doh_switch.proxy_mode(data, **switch),
    }
    return _outcome(core.dns.apply_choice(**request), name=name)


def set_auto(core, call: CommandCall) -> CommandResult:
    if call.attachment is not None:
        adapters = list(call.attachment)
    else:
        adapters = [item.guid for item in _chosen_adapters(core.dns.load_page_state(), call)]
    return _outcome(core.dns.apply_choice(action="auto", adapters=adapters), name="автоматически")


def doh(core, call: CommandCall) -> CommandResult:
    wanted = {"on": True, "off": False}.get(call.text.casefold())
    if wanted is None:
        raise CommandFailed("dns doh on или dns doh off.", code=EXIT_USAGE)
    result = core.dns.set_doh_enabled(wanted)
    text = f"Шифрование DNS {'включено' if wanted else 'выключено'}. Действует для сервера, который вы поставите следующим."
    return CommandResult(text, {"doh_enabled": wanted}, payload=result)


def _spare_name(server: str) -> str:
    return "автоматический DNS" if server == "auto" else server


def spare(core, call: CommandCall) -> CommandResult:
    """The spare DNS while Zapret DNS is silent: what stands now, and whether the program may do it."""
    if call.text:
        wanted = {"on": True, "off": False}.get(call.text.casefold())
        if wanted is None:
            raise CommandFailed("dns spare, dns spare on или dns spare off.", code=EXIT_USAGE)
        core.dns.set_spare_enabled(wanted)
    state = core.dns.load_page_state()
    text = "Запасной DNS включён: если Zapret DNS замолчит, программа временно поставит другой сервер." if state.spare_enabled else "Запасной DNS выключен."
    if state.spare_server:
        text += f" Сейчас вместо Zapret DNS стоит {_spare_name(state.spare_server)}."
    return CommandResult(text, {"enabled": state.spare_enabled, "server": state.spare_server, "since": state.spare_since})


def flush(core, _call: CommandCall) -> CommandResult:
    result = core.dns.flush_dns_cache()
    if not result.success:
        raise CommandFailed(result.message or "Кэш DNS не сброшен.", payload=result)
    return CommandResult("Кэш DNS сброшен.", {"message": result.message}, payload=result)


def speed(core, call: CommandCall) -> CommandResult:
    if call.attachment is not None:
        report = core.dns.measure_dns_latency(list(call.attachment))
        return CommandResult("", {"ms": dict(report.results)}, payload=report)
    servers = {name: data["ipv4"][0] for name, data in _providers(core.dns.load_page_state()).items() if data.get("ipv4") and not data.get("local_proxy")}
    report = core.dns.measure_dns_latency(list(servers.values()))
    rows = sorted(({"server": name, "address": ip, "ms": report.results.get(ip)} for name, ip in servers.items()), key=lambda row: (row["ms"] is None, row["ms"] or 0))
    lines = [f"{row['ms']:.0f} мс  {row['server']}" if row["ms"] is not None else f"молчит  {row['server']}" for row in rows]
    if report.intercepted:
        lines.insert(0, "Провайдер перехватывает обычные запросы DNS: эти числа про его сервер.")
    return CommandResult("\n".join(lines), {"servers": rows, "intercepted": report.intercepted}, payload=report)


def who(core, call: CommandCall) -> CommandResult:
    result = core.dns.check_dns_answering(call.text)
    data = {"owner": result.owner, "asn": result.asn, "intercepted": result.intercepted}
    text = f"Имена разбирает: {result.owner or 'не узнали'}" + (". Запросы перехватывают по пути" if result.intercepted else "")
    return CommandResult(text, data, payload=result)


def _own(result, done: str) -> CommandResult:
    data = {"servers": [dict(item) for item in result.servers], "server": result.server, "field": result.field}
    if not result.success:
        raise CommandFailed(result.error or "Не получилось.", data=data, payload=result)
    return CommandResult(done + (f" {result.notice}" if result.notice else ""), data, payload=result)


def own_save(core, call: CommandCall) -> CommandResult:
    if call.attachment is not None:
        return _own(core.dns.save_custom_server(call.attachment["server"], cancel=call.attachment.get("cancel")), "Сервер сохранён.")
    from dns.custom_servers import read_form

    form = read_form(name=call.text, doh=call.option("--doh"), addresses=call.option("--ip"))
    if form.error:
        raise CommandFailed(form.error, data={"field": form.field})
    return _own(core.dns.save_custom_server(form.server), f"Свой сервер «{form.server['name']}» сохранён.")


def _own_id(core, call: CommandCall) -> str:
    if call.option("--id"):
        return call.option("--id")
    servers = core.dns.load_page_state().custom_servers
    return str(pick_one(call.text, servers, names=lambda item: (item.get("name"),), what="Свой сервер")["id"])


def own_delete(core, call: CommandCall) -> CommandResult:
    return _own(core.dns.delete_custom_server(_own_id(core, call)), "Свой сервер удалён.")


def own_copy(core, call: CommandCall) -> CommandResult:
    return _own(core.dns.duplicate_custom_server(_own_id(core, call)), "Сделана копия своего сервера.")


_stops_lock = threading.Lock()
_stops: list[threading.Event] = []  # one for each check that is running now, whoever began it


@contextmanager
def _run(call: CommandCall, name: str, hooks: dict):
    """A check a person asked for goes ahead of the background ones (the page opens this itself) and hears «dns stop»."""
    from utils.probe_gate import user_run

    stopped, by_page = threading.Event(), hooks.get("should_stop")
    hooks["should_stop"] = lambda: stopped.is_set() or bool(by_page and by_page())
    with _stops_lock:
        _stops.append(stopped)
    try:
        with nullcontext() if call.from_window else user_run(name):
            yield
    finally:
        with _stops_lock:
            _stops.remove(stopped)


def stop_checks(_core, call: CommandCall) -> CommandResult:
    if call.attachment is not None:  # the button of a page: its own check, also one that waits for its turn
        call.attachment.stop()
        return CommandResult("Проверка останавливается.", {"stopped": 1})
    with _stops_lock:
        running = tuple(_stops)
    for stopped in running:
        stopped.set()
    return CommandResult("Проверка останавливается." if running else "Проверка DNS не идёт.", {"stopped": len(running)})


def check_domain(core, call: CommandCall) -> CommandResult:
    if not call.words:
        raise CommandFailed("Назовите сайт: dns domain rutracker.org.", code=EXIT_USAGE)
    hooks = dict(call.attachment or {})
    with _run(call, "domain_lookup", hooks):
        report = core.dns.run_domain_lookup(call.text, use_external=not call.has("--no-external"), **hooks)
    if call.from_window:
        return CommandResult("", payload=report)
    from dns.domain_lookup_plans import build_status, build_text_report
    from utils.dataclass_json import to_plain

    return CommandResult(build_text_report(report), {"status": build_status(report).text, "report": to_plain(report)}, payload=report)


def check_servers(core, call: CommandCall) -> CommandResult:
    hooks = dict(call.attachment or {})
    with _run(call, "dns_servers", hooks):
        report = core.dns.run_server_check(**hooks)
    if call.from_window:
        return CommandResult("", payload=report)
    from dns.server_check_plans import build_status, build_text_report
    from utils.dataclass_json import to_plain

    return CommandResult(build_text_report(report), {"status": build_status(report).text, "report": to_plain(report)}, payload=report)


def check_poisoning(core, call: CommandCall) -> CommandResult:
    lines: list[str] = []
    hooks = dict(call.attachment or {"log_callback": lines.append})
    with _run(call, "dns_check", hooks):
        report = core.dns.run_dns_poisoning_check(**hooks)
    return CommandResult("\n".join(lines), {"report": report}, payload=report)


def check_save(core, call: CommandCall) -> CommandResult:
    plan = core.dns.save_dns_check_results(**call.attachment)
    return CommandResult("", payload=plan)


def past(core, call: CommandCall) -> CommandResult:
    """A past check by the file of its history entry; the window draws it with the same cards."""
    reader = {
        "domain-text": "load_past_domain_lookup",
        "domain": "load_past_domain_lookup_report",
        "check": "load_past_dns_check_report",
        "check-text": "load_past_dns_check_text",
        "servers": "load_past_server_check_report",
    }[call.words[0]]
    return CommandResult("", payload=getattr(core.dns, reader)(call.attachment))


def peek(core, _call: CommandCall) -> CommandResult:
    return CommandResult("", payload=core.dns.consume_warmed_page_data())


def own_find(core, call: CommandCall) -> CommandResult:
    return CommandResult("", payload=core.dns.find_custom_server(call.text))


def provider_notice(core, call: CommandCall) -> CommandResult:
    """The advice about the provider's DNS is given once per installation."""
    if call.has("--seen"):
        core.dns.mark_isp_dns_warning_shown()
        return CommandResult("", payload=True)
    return CommandResult("", payload=bool(core.dns.is_isp_dns_warning_shown()))


_ADAPTER = ("--adapter",)
COMMANDS = (
    Command(("dns", "status"), "какой DNS стоит сейчас и на каких адаптерах", status),
    Command(("dns", "list"), "серверы, которые можно поставить", list_servers, usage="[часть имени]", takes_words=True),
    Command(("dns", "set"), "поставить сервер на подключённый адаптер", set_server, usage="<сервер>", takes_words=True,
            flags=("--yes",), options=_ADAPTER, changes=True),
    Command(("dns", "auto"), "вернуть автоматический DNS", set_auto, options=_ADAPTER, changes=True),
    Command(("dns", "doh"), "шифрование DNS: on или off", doh, usage="on|off", takes_words=True, changes=True),
    Command(("dns", "spare"), "запасной DNS, пока Zapret DNS молчит: on, off или пусто — что сейчас", spare, usage="[on|off]", takes_words=True, changes=True),
    Command(("dns", "flush"), "сбросить кэш DNS", flush, changes=True),
    Command(("dns", "speed"), "скорость серверов", speed, long=True),
    Command(("dns", "who"), "чей сервер на самом деле отвечает", who, usage="[адрес]", takes_words=True),
    Command(("dns", "own", "save"), "добавить свой сервер: --ip АДРЕСА и/или --doh ССЫЛКА", own_save, usage="<имя>", takes_words=True,
            options=("--ip", "--doh"), changes=True),
    Command(("dns", "own", "delete"), "удалить свой сервер", own_delete, usage="<имя>", takes_words=True, options=("--id",), changes=True),
    Command(("dns", "own", "copy"), "сделать копию своего сервера", own_copy, usage="<имя>", takes_words=True, options=("--id",), changes=True),
    Command(("dns", "domain"), "проверить сайт: адреса, подмена, путь", check_domain, usage="<сайт>", takes_words=True, flags=("--no-external",), long=True),
    Command(("dns", "servers"), "проверить все DNS-серверы (это долго)", check_servers, long=True),
    Command(("dns", "check"), "подменяет ли провайдер ответы DNS", check_poisoning, long=True),
    Command(("dns", "stop"), "остановить проверку сайта или DNS-серверов", stop_checks, changes=True),
    Command(("dns", "check-save"), "отчёт проверки в файл", check_save, hidden=True),
    Command(("dns", "past"), "прошлая проверка", past, takes_words=True, hidden=True),
    Command(("dns", "peek"), "состояние страницы из памяти", peek, hidden=True),
    Command(("dns", "own", "find"), "свой сервер по id", own_find, takes_words=True, hidden=True),
    Command(("dns", "notice"), "показан ли совет про DNS провайдера", provider_notice, flags=("--seen",), hidden=True),
)
