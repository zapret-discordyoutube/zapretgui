"""Windows 11: адаптеры, где сервер стоит через шифрование самой Windows, один раз переводятся на встроенный движок.

Зачем — в dns.doh_switch.proxy_mode: браузеры на Chromium спрашивают такой сервер сами, открытым текстом. Плитка, выбранная после
22.0.1.155, встаёт через движок сразу, а здесь — те, кто выбрал её раньше. Человек остаётся на том же сервере.

Попытка на каждый сервер одна: движку он не подошёл или порт 53 занят — остаётся прежний путь, и при каждом запуске его не дёргают.
"""

from __future__ import annotations

from collections.abc import Callable

from log.log import log

__all__ = ["upgrade"]


def _candidates(state) -> dict[str, list[str]]:
    """{сервер: адаптеры}, где он стоит адресами, а мог бы через движок."""
    from dns import doh_switch
    from dns.custom_servers import build_dns_providers_with_custom
    from dns.dns_providers import DNS_PROVIDERS
    from dns.page_plans import describe_adapter_dns

    if not (state.doh_supported and state.doh_enabled) or state.local_proxy_mode:
        return {}
    providers = build_dns_providers_with_custom(DNS_PROVIDERS, state.custom_servers)
    data_of = {name: data for group in providers.values() for name, data in group.items()}
    found: dict[str, list[str]] = {}
    for adapter in state.adapters:
        if adapter.is_automatic:
            continue
        name = str(describe_adapter_dns(adapter, providers, state.local_proxy_mode, state.local_proxy_server).provider or "")
        data = data_of.get(name)
        if data and not data.get("local_proxy") and doh_switch.proxy_mode(data, doh_supported=True, doh_enabled=True):
            found.setdefault(name, []).append(adapter.guid)
    return found


def upgrade(*, load_state: Callable[[], object], apply: Callable[..., dict], tried: str, remember: Callable[[str], None]) -> str:
    """Название сервера, который теперь идёт через движок; пусто — переводить нечего или не вышло. Движок у всех адаптеров один,
    поэтому переводится только сервер, который один на всех."""
    from dns import doh_switch
    from dns.custom_servers import build_dns_providers_with_custom
    from dns.dns_providers import DNS_PROVIDERS

    state = load_state()
    found = _candidates(state)
    if len(found) != 1:
        return ""
    name, adapters = next(iter(found.items()))
    if name == tried:
        return ""
    remember(name)
    data = next(dict(group[name]) for group in build_dns_providers_with_custom(DNS_PROVIDERS, state.custom_servers).values() if name in group)
    log(f"DNS: {name} переводится на встроенный шифрованный DNS: браузеры спрашивали его открытым текстом в обход Windows", "INFO")
    result = apply(action="provider", adapters=adapters, name=name, data=data, ipv6_available=state.ipv6_available,
                   proxy_mode=doh_switch.proxy_mode(data, doh_supported=True, doh_enabled=True))
    after = (result or {}).get("state")
    done = str(getattr(after, "local_proxy_server", "") or "") == name
    log(f"DNS: {name} {'работает через встроенный шифрованный DNS' if done else 'остался на шифровании самой Windows'}", "INFO")
    from reports import features

    features.dns_engine_upgrade(name, done)
    return name if done else ""
