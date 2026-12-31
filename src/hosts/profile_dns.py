"""Свежие адреса профиля hosts — у DNS-сервера самого профиля.

Профиль в «Редакторе hosts» — это ответы одного DNS-сервера (Comss DNS,
GeoHide и других): для сайтов, закрытых для России, сервер отдаёт адрес
своего посредника. Каталог hosts хранит эти ответы на день выпуска, а
серверы переводят имена на новые посредники без предупреждения (Comss
2026-11-01 перевёл 309 имён). Пока каталог не обновлён, профиль пишет в
hosts старые адреса, и сервис не открывается, хотя тот же DNS в системе
работает.

Поэтому программа спрашивает сервер профиля сама, с компьютера
пользователя — так ответ ещё и тот, что сервер даёт именно этой сети
(DNS-AI, например, подменяет адреса только домашним сетям России).
Спрашивает шифрованным запросом (DoH): обычный запрос провайдер может
перехватить и ответить за сервер. Адреса и шаблон DoH берутся из списка
серверов «Настройки DNS» (dns.dns_providers), второй копии здесь нет.

Zapret DNS здесь нет: за его адресом следит dns.zapret_dns_server. У XBOX DNS
в списке больше нет сервера — его профиль живёт на адресах каталога.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from urllib.parse import urlsplit

from dns.doh_name_addresses import doh_host_addresses as _doh_host_addresses
from log.log import log
from utils.hidden_errors import hidden_error

__all__ = ["PROFILE_SERVERS", "ask_profile", "has_server"]

# Профиль каталога hosts → название сервера в списке «Настройки DNS».
PROFILE_SERVERS: dict[str, str] = {
    "comss_dns": "Comss DNS",
    "geohide": "GeoHide",
    "astracat": "AstraCat",
    "dns_ai": "DNS-AI",
    "malw_link": "Malw.link",
}

TIMEOUT_S = 3.0
NAME_TRIES = 2  # сколько раз спросить живой сервер об одном имени: одна потеря бывает и на здоровой линии
# Сколько помнить, какой адрес сервера отвечает (пусто — не отвечает никакой). Раньше это узнавало каждое имя само:
# 35 имён ChatGPT ждали молчащий AstraCat 25 с (22.0.1.129 на win10).
SERVER_KEPT_S = 60.0
_found: dict[str, tuple[float, str]] = {}  # профиль → (когда узнали, ответивший адрес)
_errors_told: set[tuple[str, int]] = set()
_finding: defaultdict[str, threading.Lock] = defaultdict(threading.Lock)


def has_server(profile_id: str) -> bool:
    return str(profile_id or "") in PROFILE_SERVERS


def _server(profile_id: str) -> tuple[list[str], str, int, str] | None:
    """(адреса IPv4, имя для TLS, порт, путь) сервера профиля; None — спросить нечем."""
    from dns.dns_providers import iter_providers

    wanted = PROFILE_SERVERS.get(str(profile_id or ""))
    if not wanted:
        return None
    for _group, name, data in iter_providers():
        if name != wanted:
            continue
        template = urlsplit(str(data.get("doh") or ""))
        addresses = [str(item) for item in data.get("ipv4") or () if str(item or "").strip()]
        if not template.hostname or not addresses:
            return None
        return addresses, template.hostname, template.port or 443, template.path or "/dns-query"
    return None


def _first_to_answer(question, listed: list[str], own_addresses) -> str:
    """Адрес сервера, ответивший первым; пусто — не ответил никакой. Спрашиваются все разом, а адреса имени DoH
    (их ещё надо узнать) — как только стали известны."""
    pool = ThreadPoolExecutor(max_workers=max(2, len(listed) + 4), thread_name_prefix="hosts-profile-server")
    try:
        own = pool.submit(own_addresses)
        asked = {pool.submit(question, address): address for address in listed}
        waiting = {own, *asked}
        while waiting:
            done, waiting = wait(waiting, return_when=FIRST_COMPLETED)
            for item in done:
                try:
                    result = item.result()
                except Exception:
                    hidden_error()
                    continue
                if item is not own:
                    if result:
                        return asked[item]
                    continue
                for address in dict.fromkeys(str(value) for value in result):
                    if address not in listed:
                        new = pool.submit(question, address)
                        asked[new] = address
                        waiting.add(new)
        return ""
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def ask_profile(
    profile_id: str, host: str, want_ipv6: bool = False, *, query=None, host_addresses=None
) -> list[str] | None:
    """Адреса имени, которые сейчас отдаёт сервер профиля. None — сервера нет или он не ответил.

    Первое имя узнаёт за всех, какой адрес сервера отвечает: адреса из списка и адреса имени DoH спрашиваются разом.
    Не ответил никакой — остальные имена не ждут. Пустой список — сервер ответил, но адресов у
    имени нет. ``query`` и ``host_addresses`` — подмена сети для тестов.
    """
    from utils.dns_wire import RCODE_NXDOMAIN, RCODE_OK, TYPE_A, TYPE_AAAA, query_doh

    server = _server(profile_id)
    if server is None:
        return None
    listed, tls_host, port, path = server
    ask = query or query_doh

    def question(address: str, rtype: int = TYPE_A):
        try:
            result = ask(address, host, rtype, tls_host=tls_host, port=port, path=path, timeout_s=TIMEOUT_S)
        except Exception:
            hidden_error()
            return None
        if not result.answered or result.rcode not in (RCODE_OK, RCODE_NXDOMAIN):
            # «Ошибка сервера» (SERVFAIL, REFUSED) — не «у имени больше нет адресов». Она считалась ответом, и рабочие
            # посредники уходили из hosts до следующей проверки: ChatGPT у 201 человека по 4 раза за два дня (22.0.1.149–152)
            if result.answered and (profile_id, result.rcode) not in _errors_told:
                _errors_told.add((profile_id, result.rcode))  # имён десятки: строка на каждое журналу не нужна
                log(f"Hosts: DNS профиля {profile_id} на {host} ответил ошибкой (код {result.rcode}), адреса имени не меняются", "INFO")
            return None
        return result

    with _finding[profile_id]:
        found_at, address = _found.get(profile_id, (0.0, ""))
        if profile_id not in _found or time.monotonic() - found_at > SERVER_KEPT_S:
            started = time.monotonic()
            address = _first_to_answer(question, listed, lambda: (host_addresses or _doh_host_addresses)(tls_host))
            _found[profile_id] = (time.monotonic(), address)
            said = f"отвечает {address}" if address else "не ответил ни по одному адресу, свежих адресов не будет"
            log(f"Hosts: DNS-сервер профиля {profile_id} {said} · {time.monotonic() - started:.1f} с", "INFO")
    if not address:
        return None  # свежих данных нет — остаётся то, что известно
    found: list[str] = []
    for rtype in (TYPE_A, TYPE_AAAA) if want_ipv6 else (TYPE_A,):
        for _ in range(NAME_TRIES):
            result = question(address, rtype)
            if result is not None:
                found.extend(str(value).strip().lower() for value in result.values(rtype))
                break
        else:
            if rtype == TYPE_A:
                return None
    return list(dict.fromkeys(found))
