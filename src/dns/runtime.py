"""DNS-слой программы: состояние адаптеров и действия над ними.

Цепочка: dns.system_dns (платформа: Windows, NetworkManager, systemd-resolved) → dns.adapters (какие адаптеры наши)
→ этот модуль (что сделать) → dns.commands (публичные команды для фасада).

Адаптеры опознаются по GUID. Всё здесь блокирующее и вызывается только из
фоновых воркеров.
"""

from __future__ import annotations

from dataclasses import replace
from threading import RLock

from dns import system_dns
from dns.adapters import DnsAdapter, build_dns_adapters, is_dns_adapter
from dns import doh_switch
from dns.custom_servers import custom_doh_templates
from dns.dns_providers import doh_templates
from dns.reachability import check_servers
from dns.state import DnsCommandResult, DnsState
from dns.step_log import timed_step
from log.log import log
from utils.unbroken import ProgramCloses, unbroken

_warmed_state: DnsState | None = None
_warmed_lock = RLock()
# что о каждом адаптере уже сказано: страницу перечитывают раз в несколько минут, а выключенная служба Windows отвечает одно
# и то же (автоотчёт 22.0.1.130: 41 одинаковое предупреждение за ночь)
_unread: dict[str, set[str]] = {}


# ── состояние ─────────────────────────────────────────────────────────────


def load_state() -> DnsState:
    """Адаптеры для страницы DNS с их текущими DNS, наличие IPv6 и DoH."""
    interfaces = system_dns.list_interfaces()
    route = system_dns.internet_route()
    static = {}
    for interface in interfaces:
        if not is_dns_adapter(interface, route):
            continue
        try:
            static[interface.guid] = system_dns.read_static_dns(interface.guid)
            if _unread.pop(interface.guid, None):
                log(f"DNS: адаптер «{interface.name}» снова читается", "INFO")
        except system_dns.DnsBackendError as exc:
            told = _unread.setdefault(interface.guid, set())
            if str(exc) not in told:
                told.add(str(exc))
                log(f"DNS: не удалось прочитать DNS адаптера «{interface.name}»: {exc}", "WARNING")
    spare_server, spare_since, spare_enabled = _spare()
    return DnsState(
        adapters=build_dns_adapters(interfaces, route, static),
        ipv6_available=route.has_ipv6,
        doh_supported=system_dns.is_doh_supported(),
        doh_enabled=doh_switch.is_enabled(),
        local_proxy_mode=_local_proxy_mode(),
        local_proxy_server=_local_proxy_server(),
        custom_servers=tuple(load_custom_servers()),
        spare_server=spare_server,
        spare_since=spare_since,
        spare_enabled=spare_enabled,
    )


def _spare() -> tuple[str, float, bool]:
    """Запасной DNS вместо молчащего Zapret DNS: (сервер, с какого времени, разрешён ли)."""
    from dns import spare

    try:
        state = spare.current()
        return (state.server, state.since, spare.is_enabled()) if state.active else ("", 0.0, spare.is_enabled())
    except Exception as exc:
        log(f"DNS: запись о запасном DNS не прочитана: {exc}", "WARNING")
        return "", 0.0, True


def load_custom_servers() -> list[dict]:
    """Свои DNS-серверы пользователя из настроек; при сбое чтения — пустой список."""
    try:
        from settings.store import get_custom_dns_servers

        return list(get_custom_dns_servers())
    except Exception as exc:
        log(f"DNS: не удалось прочитать свои DNS-серверы: {exc}", "WARNING")
        return []


def write_doh_templates() -> dict[str, str] | None:
    """{адрес: шаблон DoH} для записи в адаптер или None, если Windows DoH не умеет.

    Шаблоны серверов программы и своих серверов пользователя; при совпадении
    адреса главнее сервер программы.

    Переключатель «Шифровать DNS (DoH)» выключен: пустой словарь. Windows при
    записи тогда снимает с адаптера прежние ссылки DoH, а не оставляет их
    (None этого не делает: поля DoH в запись не попадают).
    """
    if not system_dns.is_doh_supported():
        return None
    if not doh_switch.is_enabled():
        return {}
    return {**custom_doh_templates(load_custom_servers()), **doh_templates()}


def _local_proxy_mode() -> str:
    try:
        from dns import local_proxy

        return local_proxy.active_mode()
    except Exception as exc:
        log(f"DNS: не удалось узнать режим шифрованного DNS: {exc}", "DEBUG")
        return ""


def _local_proxy_server() -> str:
    try:
        from dns import local_proxy

        return local_proxy.active_server()
    except Exception as exc:
        log(f"DNS: не удалось узнать сервер шифрованного DNS: {exc}", "DEBUG")
        return ""


def load_page_state() -> DnsState:
    """Состояние для страницы «Настройки DNS»: то же плюс прошлая проверка серверов на этой линии."""
    from dns.line_check import load_line_check

    return replace(load_state(), line_check=load_line_check())


def warm_state() -> DnsState:
    """Загружает состояние заранее (после запуска), чтобы страница открылась сразу."""
    global _warmed_state
    state = load_page_state()
    with _warmed_lock:
        _warmed_state = state
    return state


def consume_warmed_state() -> DnsState | None:
    """Отдаёт заранее загруженное состояние один раз."""
    global _warmed_state
    with _warmed_lock:
        state, _warmed_state = _warmed_state, None
    return state


# ── действия ──────────────────────────────────────────────────────────────


def apply_dns(guids: list[str], ipv4: list[str], ipv6: list[str]) -> DnsCommandResult:
    """Прописывает DNS отмеченным адаптерам; пустые списки — вернуть автоматические.

    Обе версии протокола пишутся всегда: если у сервера нет IPv6-адресов,
    IPv6 возвращается в автоматический режим, чтобы на адаптере не осталось
    IPv6-адресов прежнего сервера.

    Пишем только адаптерам, которые сейчас есть на странице: Windows молча
    принимает любой GUID и заводит под него ветку реестра, поэтому
    исчезнувший адаптер надо отсечь до записи.

    Сервер, который из сети пользователя не отвечает ни одним способом, не
    ставится вовсе (dns.reachability): его мог заблокировать провайдер, и с
    ним компьютер остался бы без DNS.
    """
    guids = list(dict.fromkeys(str(item or "").strip() for item in guids if str(item or "").strip()))
    with timed_step("чтение адаптеров"):
        adapters = {adapter.guid: adapter for adapter in load_state().adapters}
        names = {guid: adapter.name for guid, adapter in adapters.items()}
    with timed_step("шаблоны шифрования Windows"):
        templates = write_doh_templates()
    with timed_step(f"проверка сервера {', '.join(ipv4 or ipv6 or []) or 'автоматический'}"):
        reach = check_servers(list(ipv4 or []), list(ipv6 or []), templates)
    if reach.blocked:
        log(f"DNS: {reach.blocked}", "INFO")  # ответ человеку: сервер закрыт на его линии, DNS остался прежним
        return DnsCommandResult(success=False, message=reach.blocked, affected_count=0, total_count=len(guids))
    errors: list[str] = []
    try:
        # выход (и обновление) дождётся конца записи: половина адаптеров с новым DNS, половина со старым — хуже любого из двух
        with unbroken("запись DNS"):
            for guid in guids:
                if guid not in names:
                    errors.append(f"адаптер {guid} не найден — он отключён или удалён")
                    continue
                try:
                    with timed_step(f"запись DNS адаптеру «{names[guid]}»"):
                        system_dns.write_dns(guid, ipv4, ipv6=False, doh_templates=templates)
                        system_dns.write_dns(guid, ipv6, ipv6=True, doh_templates=templates)
                except (system_dns.DnsBackendError, ValueError) as exc:
                    errors.append(f"«{names[guid]}»: {exc}{_put_back(adapters[guid], templates)}")
    except ProgramCloses as exc:
        log(f"DNS: {exc}", "INFO")
        return DnsCommandResult(success=False, message="Программа закрывается: DNS не изменён.", affected_count=0, total_count=len(guids))
    if len(errors) < len(guids):
        with timed_step("очистка кэша DNS"):
            system_dns.flush_resolver_cache()
    message = "; ".join(errors)
    if message:
        log(f"DNS: {message}", "WARNING")
    affected = len(guids) - len(errors)
    if reach.doh_closed and affected:
        log("DNS: шифрованный путь (DoH) до сервера закрыт — Windows спрашивает его обычными запросами", "INFO")
    return DnsCommandResult(
        success=not errors,
        message=message,
        affected_count=affected,
        total_count=len(guids),
        doh_closed=reach.doh_closed and affected > 0,
    )


def _put_back(adapter: DnsAdapter, templates) -> str:
    """Запись сорвалась посередине: человеку скажут «не применено», значит, и на адаптере должен остаться прежний DNS."""
    try:
        system_dns.write_dns(adapter.guid, list(adapter.static_ipv4), ipv6=False, doh_templates=templates)
        system_dns.write_dns(adapter.guid, list(adapter.static_ipv6), ipv6=True, doh_templates=templates)
    except (system_dns.DnsBackendError, ValueError) as exc:
        return f" (прежний DNS вернуть тоже не вышло: {exc})"
    return " (прежний DNS возвращён)"


def reset_to_auto(guids: list[str]) -> DnsCommandResult:
    return apply_dns(guids, [], [])


def flush_dns_cache() -> DnsCommandResult:
    if system_dns.flush_resolver_cache():
        return DnsCommandResult(success=True)
    return DnsCommandResult(success=False, message="Windows не смогла очистить кэш DNS")


# ── шифрованный DNS (встроенный dnscrypt-proxy) ───────────────────────────


def _addresses_in_use() -> list[str]:
    """Все адреса DNS на адаптерах страницы: по ним решается, нужен ли ещё встроенный движок.

    И «автоматические» тоже: так выглядит адаптер, чьи настройки Windows не отдала (ошибки 1722 и 1053 в отчётах). 127.0.0.1
    роутер не выдаёт никогда, а без этого движок убирали из-под адаптера, который им пользуется.
    """
    return [
        address
        for adapter in load_state().adapters
        for address in (*adapter.static_ipv4, *adapter.static_ipv6, *adapter.auto_ipv4, *adapter.auto_ipv6)
    ]


def adapters_on_engine() -> tuple[DnsAdapter, ...]:
    """Адаптеры, которые спрашивают имена у встроенного движка (127.0.0.1 или ::1)."""
    from dns.local_proxy import is_ours, uses_local_proxy

    if not is_ours():
        return ()
    return tuple(item for item in load_state().adapters if uses_local_proxy((*item.static_ipv4, *item.static_ipv6)))


def start_local_proxy(mode: str, *, upstreams=(), server_name: str = "") -> DnsCommandResult:
    """Запускает шифрованный DNS; адаптеры не трогает — их пишет apply_dns после успеха.

    upstreams и server_name — серверы и название плитки для режима DoH.
    """
    from dns import local_proxy

    result = local_proxy.start(mode, upstreams=tuple(upstreams), server_name=server_name)
    from reports.features import encrypted_dns

    encrypted_dns(mode, server_name, success=result.success, no_server=result.no_server, message=result.message)
    if not result.success:
        # молчащий сервер — не поломка программы: прежний DNS цел, причину видит человек, счёт ведёт отчёт
        log(f"DNS: шифрованный DNS ({mode}{f', {server_name}' if server_name else ''}) не запущен: {result.message}",
            "INFO" if result.no_server else "WARNING")
    return DnsCommandResult(success=result.success, message=result.message, listen_ipv6=result.listen_ipv6)


def stop_local_proxy_if_unused() -> bool:
    """После смены DNS: движок убирается, если на 127.0.0.1 больше никто не смотрит. Зовёт её только новый выбор — и он отменяет
    возврат адаптеров движку (dns.engine_watch): человек решил сам."""
    from dns import local_proxy
    from settings.store import get_dns_engine_lost, set_dns_engine_lost

    if get_dns_engine_lost():
        set_dns_engine_lost([])

    return local_proxy.stop_if_unused(_addresses_in_use())


def repair_local_proxy() -> str:
    """Проверка шифрованного DNS при запуске программы (см. local_proxy.repair)."""
    from dns import local_proxy

    from settings.store import get_dns_engine_lost

    # движок ждёт, когда его серверы оживут (dns.engine_watch): без адаптеров, но нужный
    waiting = [local_proxy.LISTEN_IPV4] if get_dns_engine_lost() else []
    summary = local_proxy.repair([*_addresses_in_use(), *waiting])
    if summary:
        log(f"DNS: {summary}", "INFO")
        system_dns.flush_resolver_cache()
    return summary


def give_back_to_engine(guids: list[str]) -> int:
    """Возвращает движку адаптеры, где всё ещё автоматический DNS; выбранное человеком за это время не трогается."""
    free = [item.guid for item in load_state().adapters if item.guid in set(guids) and item.is_automatic]
    if not free:
        return 0
    from dns.local_proxy_config import LISTEN_IPV4, LISTEN_IPV6
    from dns.local_proxy_windows import answers

    return apply_dns(free, [LISTEN_IPV4], [LISTEN_IPV6] if answers(LISTEN_IPV6) else []).affected_count


def adapters_with_static_dns() -> tuple[DnsAdapter, ...]:
    return tuple(adapter for adapter in load_state().adapters if not adapter.is_automatic)


__all__ = [
    "adapters_with_static_dns",
    "apply_dns",
    "consume_warmed_state",
    "flush_dns_cache",
    "load_custom_servers",
    "load_page_state",
    "load_state",
    "repair_local_proxy",
    "reset_to_auto",
    "start_local_proxy",
    "stop_local_proxy_if_unused",
    "warm_state",
    "write_doh_templates",
]
