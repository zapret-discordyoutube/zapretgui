"""Другой адрес сайта, когда провайдер закрыл его адрес (событие ядра «addr_blocked»).

Оркестратор видит: на одном адресе сайта не помогла ни одна из многих стратегий, запрос уходит и
ответа нет никогда. Так провайдер закрывает адрес, а не имя, и обход тут бессилен (playtester.io на
216.150.1.1 у одного провайдера 2026-12-18: 12 стратегий, все «запрос уходил повторно без ответа»;
другие адреса того же Vercel работали). Тогда программа сама ищет имени другой адрес:

1. спрашивает имя у нескольких эталонных DNS-серверов шифрованным запросом — у CDN ответ зависит от
   сервера и места, и адресов набирается несколько;
2. добавляет соседей известных адресов в той же сети (hosts.address_scan.neighbours);
3. отсеивает, кто принимает соединение (hosts.address_probe.sweep), и настоящей пробой с именем
   сайта (check_address) выбирает первый отвечающий;
4. пишет его в свой блок hosts на сутки (hosts.address_fallback_block) и чистит кэш DNS Windows.

Сеть ходит только по сигналу беды (utils.probe_gate: Why.SIGNAL) — как поиск адресов hosts.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

__all__ = ["Fallback", "find_alternative", "apply_fallback"]

# сколько соседей проверять соединением и сколько лучших проверять настоящей пробой
NEIGHBOURS_LIMIT = 48
PROBE_LIMIT = 6


@dataclass(frozen=True, slots=True)
class Fallback:
    host: str
    bad_ip: str
    ip: str = ""
    tried: int = 0


def _dns_answers(host: str) -> list[str]:
    from utils.dns_reference import REFERENCE_RESOLVERS
    from utils.dns_wire import TYPE_A, query_doh

    found: list[str] = []
    for resolver in REFERENCE_RESOLVERS:
        try:
            answer = query_doh(resolver.address, host, TYPE_A, timeout_s=3.0)
            values = answer.values(TYPE_A) if answer is not None else []
        except Exception:
            values = []
        for value in values:
            if value not in found:
                found.append(str(value))
    return found


def find_alternative(
    host: str,
    bad_ip: str,
    *,
    resolve: Callable[[str], list[str]] | None = None,
    neighbours: Callable[[list[str]], list[str]] | None = None,
    sweep: Callable[[list[str]], dict[str, float]] | None = None,
    probe: Callable[[str, str], bool] | None = None,
) -> Fallback:
    """Рабочий адрес имени вместо закрытого ``bad_ip``; пустой ip — не нашлось."""
    if resolve is None:
        resolve = _dns_answers
    if neighbours is None:
        from hosts.address_scan import neighbours as _neighbours

        def neighbours(known: list[str]) -> list[str]:
            return _neighbours(known, limit=NEIGHBOURS_LIMIT)

    if sweep is None:
        from hosts.address_probe import sweep as _sweep

        sweep = _sweep
    if probe is None:
        from hosts.address_probe import ALIVE, check_address

        def probe(ip: str, name: str) -> bool:
            return check_address(ip, name).verdict == ALIVE

    bad = str(bad_ip or "").strip()
    v4 = ":" not in bad
    answers = [ip for ip in resolve(host) if ip != bad and (":" not in ip) == v4]
    candidates = list(dict.fromkeys([*answers, *neighbours([bad, *answers])]))
    candidates = [ip for ip in candidates if ip != bad]
    if not candidates:
        return Fallback(host, bad)
    accepted = sweep(candidates)
    # адреса из DNS — первыми: это адреса самого сайта; соседи — по скорости соединения
    ordered = [ip for ip in answers if ip in accepted] + sorted(
        (ip for ip in accepted if ip not in answers), key=lambda ip: accepted[ip]
    )
    tried = 0
    for ip in ordered[:PROBE_LIMIT]:
        tried += 1
        if probe(ip, host):
            return Fallback(host, bad, ip, tried)
    return Fallback(host, bad, "", tried)


def apply_fallback(found: Fallback, *, write: Callable[[str, str], bool] | None = None, flush: Callable[[], object] | None = None) -> bool:
    """Записать найденный адрес в hosts на сутки и очистить кэш DNS Windows."""
    if not found.ip:
        return False
    if write is None:
        from hosts.address_fallback_block import set_entry

        def write(name: str, ip: str) -> bool:
            return set_entry(name, ip)

    if flush is None:
        from dns.commands import flush_dns_cache

        flush = flush_dns_cache
    if not write(found.host, found.ip):
        return False
    try:
        flush()
    except Exception:
        pass
    return True
