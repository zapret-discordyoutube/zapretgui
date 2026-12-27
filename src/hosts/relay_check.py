"""Отвечает ли сервер-посредник профиля из сети пользователя.

Профиль в «Редакторе hosts» направляет имена сервиса на адрес посредника. Если
провайдер заблокировал этот адрес, запись в hosts не откроет сервис, а сломает
его: сайт перестанет открываться совсем. Поэтому перед записью программа
пробует соединиться с каждым посредником и не пишет строки, если он молчит.

Какие адреса считать посредниками, решает каталог (`get_relay_addresses`): это
адреса, через которые профиль ведёт много сервисов сразу. Угадывать посредник по
числу имён нельзя: настоящий адрес сайта тоже бывает общим для десятка имён и
при этом из России не отвечает — так ошибались версии 21.1.7.116–119.
"""

from __future__ import annotations

import socket
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

CONNECT_TIMEOUT_S = 3.0
RELAY_PORT = 443
# Одна потеря — ещё не блокировка: молчащий посредник пробуется второй раз. Второй раз начинается, не дожидаясь конца
# первого: подряд они держали человека 6,5 с на каждом молчащем адресе.
RETRY_PAUSE_S = 0.7
# Почти всё время — ожидание молчащих, поэтому все посредники профиля спрашиваются разом.
MAX_WORKERS = 24
# Контроль «интернет вообще есть»: российские адреса, которые не блокируют. Если молчат
# и они, вина не на провайдере, а на связи — винить посредника было бы неправдой.
CONTROL_ADDRESSES = ("77.88.8.8", "87.250.250.242")


def relay_addresses(rows: list[tuple[str, str]], known_relays: set[str]) -> list[str]:
    """Посредники среди адресов строк hosts, по порядку первого появления."""
    known = {str(address).strip().casefold() for address in known_relays}
    found: list[str] = []
    for _domain, ip in rows:
        address = str(ip or "").strip()
        if address and address.casefold() in known and address not in found:
            found.append(address)
    return found


def _connect_once(address: str) -> bool:
    try:
        with socket.create_connection((address, RELAY_PORT), timeout=CONNECT_TIMEOUT_S):
            return True
    except OSError:
        return False


def _connects(address: str) -> bool:
    """Соединяется ли адрес: две попытки внахлёст, годится любая."""
    pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="hosts-relay-try")
    try:
        first = pool.submit(_connect_once, address)
        try:
            if first.result(timeout=RETRY_PAUSE_S):
                return True
            time.sleep(RETRY_PAUSE_S)  # отказ пришёл сразу
        except TimeoutError:
            pass
        return any(attempt.result() for attempt in as_completed((first, pool.submit(_connect_once, address))))
    finally:
        pool.shutdown(wait=False)


def internet_reachable() -> bool:
    """Есть ли связь с интернетом: отвечает хоть один контрольный адрес."""
    pool = ThreadPoolExecutor(max_workers=len(CONTROL_ADDRESSES), thread_name_prefix="hosts-control")
    try:
        # две попытки на адрес, как у посредника: одна потеря у Яндекса не значит «нет связи» (e2e 2026-12-18:
        # «Нет связи с интернетом» при живой сети отменило запись hosts). Первый ответ решает: молчащего соседа не ждём
        return any(answer.result() for answer in as_completed([pool.submit(_connects, address) for address in CONTROL_ADDRESSES]))
    finally:
        pool.shutdown(wait=False)


def unreachable_relays(
    rows: list[tuple[str, str]], known_relays: set[str], *, ipv6: bool = True, answers: dict[str, bool] | None = None
) -> list[str]:
    """Посредники из строк hosts, с которыми не удалось соединиться.

    ``answers`` — что уже узнали в этой же записи (адрес → соединился ли): молчащий посредник держит проверку до 3,7 с,
    а одна запись спрашивала его до трёх раз.

    ``ipv6=False`` — у компьютера нет IPv6: такие посредники не проверяются и
    недоступными не считаются (запись IPv6 в hosts и так отфильтруется).
    """
    relays = [address for address in relay_addresses(rows, known_relays) if ipv6 or ":" not in address]
    known = {} if answers is None else answers
    asked = [address for address in relays if address not in known]
    if asked:
        with ThreadPoolExecutor(max_workers=min(MAX_WORKERS, len(asked)), thread_name_prefix="hosts-relay") as pool:
            known.update(zip(asked, pool.map(_connects, asked)))
    return [address for address in relays if not known[address]]


__all__ = ["internet_reachable", "relay_addresses", "unreachable_relays"]
