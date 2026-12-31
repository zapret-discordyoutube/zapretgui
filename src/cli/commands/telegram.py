"""telegram status / start / stop / restart / settings / set / unblock: the built-in proxy for Telegram."""

from __future__ import annotations

import time

from cli.model import EXIT_USAGE, Command, CommandCall, CommandFailed, CommandResult

SAVE_WAIT_S = 5.0
_SECRET = ("mtproxy_secret", "upstream_password")
_SWITCH = {"on": True, "off": False}
# The word a person types -> (the action of the core, the field of its state, how the value is written).
SETTINGS = {
    "host": ("host", "host", "text"),
    "port": ("port", "port", "number"),
    "mode": ("proxy_mode", "mode", "text"),
    "secret": ("mtproxy_secret", "mtproxy_secret", "text"),
    "fake-tls-domain": ("fake_tls_domain", "fake_tls_domain", "text"),
    "upstream": ("upstream_enabled", "upstream_enabled", "switch"),
    "upstream-udp": ("upstream_udp_enabled", "upstream_udp_enabled", "switch"),
    "cloudflare": ("cloudflare_enabled", "cloudflare_enabled", "switch"),
    "cloudflare-domains": ("cloudflare_domains", "cloudflare_domains", "text"),
    "cloudflare-worker": ("cloudflare_worker_enabled", "cloudflare_worker_enabled", "switch"),
    "cloudflare-worker-domains": ("cloudflare_worker_domains", "cloudflare_worker_domains", "text"),
    "pool-size": ("pool_size", "pool_size", "number"),
    "buffer-kb": ("buffer_kb", "buffer_kb", "number"),
    "open-link-at-start": ("auto_deeplink", "auto_deeplink", "switch"),
}


def _state(core):
    return core.telegram_proxy.load_page_initial_state().settings


def status(core, _call: CommandCall) -> CommandResult:
    manager = core.telegram_proxy.get_proxy_manager()
    settings = _state(core)
    running = bool(manager.is_running)
    port = manager.port if running else settings.port
    data = {"running": running, "host": manager.host if running else settings.host, "port": port, "mode": manager.mode if running else settings.mode}
    return CommandResult(f"Telegram Proxy {'работает' if running else 'выключен'}, порт {port}, режим {data['mode']}", data)


def _wait_for_saves(core) -> None:
    """The start reads the settings from the storage: the values of the page must be there first."""
    until = time.monotonic() + SAVE_WAIT_S
    while core.telegram_proxy.has_pending_settings_saves() and time.monotonic() < until:
        time.sleep(0.05)


def start(core, call: CommandCall) -> CommandResult:
    proxy = core.telegram_proxy
    if not call.from_window and proxy.is_running():
        return CommandResult("Telegram Proxy уже работает.", {"running": True, "already": True})
    if not call.from_window:
        _wait_for_saves(core)
    if not proxy.start_now():
        reason = str(getattr(proxy.get_proxy_manager(), "start_error", "") or "") or "причина в журнале прокси (tg_proxy.log)"
        raise CommandFailed(f"Telegram Proxy не запустился: {reason}.", data={"running": False, "reason": reason})
    if not call.has("--step"):
        proxy.set_enabled(True)
    return CommandResult("Telegram Proxy запущен.", {"running": True, "port": proxy.get_proxy_manager().port})


def stop(core, call: CommandCall) -> CommandResult:
    proxy = core.telegram_proxy
    proxy.stop_now(tell=not call.has("--quiet"))
    if not call.has("--step"):
        proxy.set_enabled(False)
    return CommandResult("Telegram Proxy остановлен.", {"running": False})


def restart(core, call: CommandCall) -> CommandResult:
    core.telegram_proxy.stop_now(tell=False)
    return start(core, CommandCall(from_window=True))


def remember(core, call: CommandCall) -> CommandResult:
    core.telegram_proxy.set_enabled(call.text == "on")
    return CommandResult("")


def toggle(core, call: CommandCall) -> CommandResult:
    return stop(core, call) if core.telegram_proxy.is_running() else start(core, CommandCall())


def _shown(name: str, value: object) -> object:
    if name in _SECRET:
        return "задан" if value else ""
    return list(value) if isinstance(value, tuple) else value


def list_settings(core, _call: CommandCall) -> CommandResult:
    state = _state(core)
    rows = {name: _shown(field, getattr(state, field)) for name, (_action, field, _kind) in SETTINGS.items()}
    words = {True: "on", False: "off"}
    width = max(map(len, rows))
    text = "\n".join(f"{name.ljust(width)}  {words[value] if isinstance(value, bool) else value}" for name, value in rows.items())
    return CommandResult(text, {"settings": rows})


def set_setting(core, call: CommandCall) -> CommandResult:
    if call.attachment is not None:  # the queue of the page: it lives in the window thread and keeps the order of the saves
        core.telegram_proxy.request_settings_save(**call.attachment)
        return CommandResult("")
    name = call.words[0].casefold() if call.words else ""
    if name not in SETTINGS or len(call.words) < 2:
        raise CommandFailed(f"telegram set <имя> <значение>. Имена: {', '.join(SETTINGS)}.", code=EXIT_USAGE)
    action, _field, kind = SETTINGS[name]
    value = " ".join(call.words[1:])
    if kind == "switch":
        if value not in _SWITCH:
            raise CommandFailed(f"{name}: on или off.", code=EXIT_USAGE)
        core.telegram_proxy.save_settings_action(action, enabled=_SWITCH[value])
    elif kind == "number":
        if not value.isdigit():
            raise CommandFailed(f"{name}: нужно число.", code=EXIT_USAGE)
        core.telegram_proxy.save_settings_action(action, port=int(value), value=int(value))
    else:
        core.telegram_proxy.save_settings_action(action, host=value, value=value)
    shown = _shown(SETTINGS[name][1], getattr(_state(core), SETTINGS[name][1]))
    tail = " Подействует после telegram restart." if core.telegram_proxy.is_running() else ""
    return CommandResult(f"{name} сохранён.{tail}", {"name": name, "value": shown})


def hosts(core, call: CommandCall) -> CommandResult:
    """The Telegram names in the hosts file; the words are the ones of the page."""
    from telegram_proxy.runtime.plans import TELEGRAM_HOSTS_ACTIONS
    from utils.dataclass_json import to_plain

    action = call.text or "status"
    if action not in TELEGRAM_HOSTS_ACTIONS:
        raise CommandFailed(f"telegram hosts {'|'.join(TELEGRAM_HOSTS_ACTIONS)}.", code=EXIT_USAGE)
    result = core.telegram_proxy.run_telegram_hosts_action(action)
    data = {"action": action, "changed": bool(result.changed), "status": to_plain(result.status)}
    if not result.ok:
        raise CommandFailed(result.message or "Файл hosts не прочитан.", data=data, payload=result)
    return CommandResult(result.message or ("Файл hosts изменён." if result.changed else "Файл hosts прочитан, подробности в --json."), data, payload=result)


def check(core, call: CommandCall) -> CommandResult:
    """The whole diagnosis of the page: which way to Telegram works."""
    port, progress = call.attachment or (core.telegram_proxy.get_proxy_manager().port or _state(core).port, None)
    text = core.telegram_proxy.run_diagnostics(proxy_port=int(port), progress_callback=progress)
    return CommandResult(f"Диагностика Telegram, порт прокси {int(port)}:\n{text}", {"port": int(port), "report": text}, payload=text)


def check_cloudflare(core, call: CommandCall) -> CommandResult:
    kind = call.text or "domain"
    if kind not in ("domain", "worker"):
        raise CommandFailed("telegram check-cloudflare domain или worker.", code=EXIT_USAGE)
    state = _state(core) if call.attachment is None else None
    domains, timeout = call.attachment or (state.cloudflare_worker_domains if kind == "worker" else state.cloudflare_domains, 6.0)
    result = core.telegram_proxy.check_cloudflare_connectivity(kind, domains, timeout=timeout)
    entries = [{"host": entry.host, "ok": bool(entry.ok), "error": str(entry.error or "")} for entry in result.entries]
    lines = [result.summary(), *(f"  {'работает' if row['ok'] else 'не отвечает'}  {row['host']}  {row['error']}".rstrip() for row in entries)]
    if not result.ok and not call.from_window:
        raise CommandFailed("\n".join(lines), data={"kind": kind, "entries": entries})
    return CommandResult("\n".join(lines), {"kind": kind, "entries": entries}, payload=result)


def relay(core, call: CommandCall) -> CommandResult:
    found = core.telegram_proxy.check_relay_reachable(timeout=float(call.attachment or 5.0))
    text = f"Сервер Telegram отвечает за {found['ms']:.0f} мс." if found.get("reachable") else "Сервер Telegram не отвечает."
    if not found.get("reachable") and not call.from_window:
        raise CommandFailed(text, data=dict(found))
    return CommandResult(text, dict(found), payload=found)


def _opened(result) -> CommandResult:
    if not result.ok:
        raise CommandFailed(result.log_line or "Не открылось.", payload=result)
    return CommandResult("Открыто.", payload=result)


def open_log(core, call: CommandCall) -> CommandResult:
    if call.attachment is None:
        from log.log import LOG_FILE

        return _opened(core.telegram_proxy.open_log_file(LOG_FILE))
    args, kwargs = call.attachment
    return _opened(core.telegram_proxy.open_log_file(*args, **kwargs))


def open_link(core, call: CommandCall) -> CommandResult:
    args, kwargs = call.attachment
    return _opened(core.telegram_proxy.open_external_link(*args, **kwargs))


def link(core, call: CommandCall) -> CommandResult:
    """The link that sets the proxy up in Telegram. It carries the secret of MTProxy, so the journal never shows it."""
    from telegram_proxy.config.settings import build_device_proxy_url, build_proxy_url

    form = call.attachment  # what stands in the fields of the page: the last letter may not be saved yet
    if form is None:
        settings = _state(core)
        form = {
            "host": settings.host, "port": settings.port, "mode": settings.mode, "mtproxy_secret": settings.mtproxy_secret,
            "fake_tls_domain": settings.fake_tls_domain,
        }
    url = (build_device_proxy_url if call.has("--device") else build_proxy_url)(**form)
    if not url:
        raise CommandFailed("Ссылки для другого устройства нет: прокси открыт только этому компьютеру или у него нет адреса в домашней сети.")
    if call.has("--open"):
        result = core.telegram_proxy.open_external_link(url, success_log="Ссылка прокси открыта в Telegram", error_prefix="Ссылка прокси не открылась")
        return CommandResult(_opened(result).text, {"opened": True})
    return CommandResult(url, {"link": url})


def address(core, call: CommandCall) -> CommandResult:
    """What a phone in the home network types as the server; the page shows it beside the button that copies the link."""
    from telegram_proxy.config.settings import device_link_host

    found = device_link_host(call.attachment if call.attachment is not None else _state(core).host)
    return CommandResult(found or "Прокси открыт только этому компьютеру, или у него нет адреса в домашней сети.", {"address": found})


def apply_upstream(core, _call: CommandCall) -> CommandResult:
    """The outer proxy of the settings goes into the running one: the connections of Telegram are not dropped."""
    proxy = core.telegram_proxy
    if not proxy.is_running() or not proxy.get_proxy_manager().apply_upstream_config(proxy.build_upstream_config()):
        raise CommandFailed("Внешний прокси не применён: Telegram Proxy не работает.")
    return CommandResult("Внешний прокси применён без перезапуска.")


COMMANDS = (
    Command(("telegram", "status"), "встроенный прокси для Telegram: работает ли, порт, режим", status),
    Command(("telegram", "start"), "запустить прокси для Telegram", start, flags=("--step",), changes=True),
    Command(("telegram", "stop"), "остановить прокси для Telegram", stop, flags=("--step", "--quiet"), changes=True),
    Command(("telegram", "restart"), "перезапустить прокси для Telegram", restart, changes=True),
    Command(("telegram", "settings"), "настройки прокси (секрет и пароль не показываются)", list_settings),
    Command(("telegram", "set"), "изменить настройку прокси", set_setting, usage="<имя> <значение>", takes_words=True, changes=True, private_after=1),
    Command(("telegram", "check"), "диагностика: каким путём Telegram открывается (до минуты)", check, long=True),
    Command(("telegram", "check-cloudflare"), "отвечают ли домены Cloudflare из настроек", check_cloudflare, usage="[domain|worker]", takes_words=True),
    Command(("telegram", "relay"), "отвечает ли сервер Telegram, к которому идёт прокси", relay),
    Command(("telegram", "apply-upstream"), "применить внешний прокси из настроек без перезапуска", apply_upstream, changes=True),
    Command(("telegram", "toggle"), "включить или выключить прокси", toggle, hidden=True, changes=True),
    Command(("telegram", "hosts"), "имена Telegram в файле hosts: проверить, добавить, убрать", hosts, usage="status|add|remove", takes_words=True, changes=True),
    Command(("telegram", "link"), "ссылка для настройки Telegram на этот прокси (--device: для телефона, --open: открыть её в Telegram)", link, flags=("--open", "--device"), changes=True),
    Command(("telegram", "address"), "адрес прокси для телефона в домашней сети", address),
    Command(("telegram", "remember"), "включать ли прокси при запуске", remember, takes_words=True, hidden=True, window_only=True),
    Command(("telegram", "open-log"), "журнал прокси в папке", open_log, hidden=True, changes=True),
    Command(("telegram", "open-link"), "ссылка со страницы прокси", open_link, hidden=True, window_only=True, changes=True),
)
