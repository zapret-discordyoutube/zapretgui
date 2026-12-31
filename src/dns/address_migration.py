"""Замена устаревших адресов DNS-провайдеров в настройках сетевых адаптеров.

Пользователь когда-то выбрал провайдера (например, Xbox DNS), и Windows
запомнила его адреса в ручных настройках адаптера. Когда провайдер меняет
адреса, старые перестают работать. При запуске программа находит на
адаптерах только адреса из OUTDATED_DNS_ADDRESS_REPLACEMENTS и прежние адреса
своего Zapret DNS (dns.zapret_dns_server) и меняет их на новые. Автоматически полученные (DHCP) и любые другие адреса не трогаются.

Если провайдер закрылся, замена ведёт на другой сервер того же назначения.
Сервер только с шифрованием (обычный DNS у него закрыт) годится в замену лишь
там, где Windows умеет DoH: на остальных такие замены пропускаются, и старые
адреса остаются как были (usable_replacements).
"""

from __future__ import annotations

import ipaddress
from collections.abc import Mapping

from log.log import log


def _canonical_ip(value: str) -> str:
    text = str(value or "").strip()
    try:
        return ipaddress.ip_address(text).compressed
    except ValueError:
        return text.casefold()


def plan_dns_server_migration(
    servers: list[str],
    replacements: Mapping[str, str],
    removals: tuple[str, ...] = (),
) -> list[str] | None:
    """Возвращает новый список DNS или None, если менять нечего.

    Порядок и чужие адреса сохраняются, старые адреса заменяются на месте,
    адреса из removals (прежний сервер, которому нет замены) убираются,
    повторы после замены убираются. Пустой итог — адаптер вернётся к
    автоматическим DNS.
    """
    removed = {_canonical_ip(item) for item in removals if str(item or "").strip()}
    canonical_replacements = {
        _canonical_ip(old): str(new).strip()
        for old, new in dict(replacements or {}).items()
        if str(old or "").strip() and str(new or "").strip()
    }
    current = [str(item).strip() for item in (servers or []) if str(item or "").strip()]
    replaced_any = False
    result: list[str] = []
    seen: set[str] = set()
    for server in current:
        if _canonical_ip(server) in removed:
            replaced_any = True
            continue
        replacement = canonical_replacements.get(_canonical_ip(server))
        if replacement is not None:
            replaced_any = True
            server = replacement
        key = _canonical_ip(server)
        if key in seen:
            continue
        seen.add(key)
        result.append(server)
    return result if replaced_any else None


def usable_replacements(replacements: Mapping[str, str], *, doh_supported: bool) -> dict[str, str]:
    """Замены, которые можно делать на этой Windows.

    Без DoH убирает замены на серверы только с шифрованием: спросить такой
    сервер система не сможет, и адаптер остался бы без рабочего DNS.
    """
    from dns.dns_providers import find_provider_by_address, is_encrypted_only

    usable: dict[str, str] = {}
    for old, new in dict(replacements or {}).items():
        found = find_provider_by_address(str(new))
        if not doh_supported and found is not None and is_encrypted_only(found[2]):
            continue
        usable[old] = new
    return usable


def outdated_address_plan() -> tuple[dict[str, str], tuple[str, ...]]:
    """Все замены и удаления сейчас: чужие провайдеры и прежние адреса своего Zapret DNS."""
    from dns import provider_addresses, zapret_dns_server
    from dns.dns_providers import OUTDATED_DNS_ADDRESS_REPLACEMENTS

    replacements = {
        **OUTDATED_DNS_ADDRESS_REPLACEMENTS,
        **provider_addresses.address_replacements(),
        **zapret_dns_server.address_replacements(),
    }
    return replacements, zapret_dns_server.dropped_ipv6()


def migrate_outdated_dns_addresses(
    replacements: Mapping[str, str] | None = None,
    removals: tuple[str, ...] | None = None,
) -> list[str]:
    """Меняет старые адреса провайдеров на адаптерах страницы DNS.

    Трогает только адреса, прописанные вручную; автоматические (DHCP) не
    меняются. Возвращает список изменений в виде строк для лога.
    """
    from dns import runtime, system_dns

    if replacements is None:
        replacements, planned_removals = outdated_address_plan()
        removals = planned_removals if removals is None else removals
    removals = tuple(removals or ())

    templates = runtime.write_doh_templates()
    # {} — переключатель «Шифровать DNS» выключен: серверу только с шифрованием обычный запрос не задать, и адаптер, переведённый
    # на него, остался бы без DNS. None — шифровать не умеет сама Windows.
    replacements = usable_replacements(replacements, doh_supported=bool(templates))
    changes: list[str] = []
    for adapter in runtime.adapters_with_static_dns():
        for ipv6, current in ((False, adapter.static_ipv4), (True, adapter.static_ipv6)):
            new_servers = plan_dns_server_migration(list(current), replacements, removals)
            if new_servers is None:
                continue
            family = "IPv6" if ipv6 else "IPv4"
            summary = f"{adapter.name} ({family}): {', '.join(current)} -> {', '.join(new_servers) or 'автоматически'}"
            try:
                system_dns.write_dns(adapter.guid, new_servers, ipv6=ipv6, doh_templates=templates)
            except system_dns.DnsBackendError as exc:
                log(f"DNS: не удалось заменить старые адреса провайдера: {summary}: {exc}", "WARNING")
                continue
            log(f"DNS: старые адреса провайдера заменены на новые: {summary}", "INFO")
            changes.append(summary)
    if changes:
        system_dns.flush_resolver_cache()
    return changes


__all__ = [
    "migrate_outdated_dns_addresses",
    "outdated_address_plan",
    "plan_dns_server_migration",
    "usable_replacements",
]
