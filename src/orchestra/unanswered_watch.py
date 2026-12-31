"""Адреса, которые не отвечают на само соединение: бан по IP (владелец 2026-12-18: pornhub 66.254.114.41, Instagram).

Когда провайдер закрыл адрес целиком, браузер шлёт первый пакет соединения (SYN, «можно подключиться?») и
ответа не получает. До запроса с именем сайта дело не доходит, и движок обхода такого соединения не видит
вовсе: его стратегии работают с запросом, а запроса нет. Журнал оркестратора молчал, будто сайта не было.

Windows знает такие соединения сама: они висят в таблице TCP в состоянии SYN_SENT. Этот модуль раз в две
секунды читает таблицу, и соединение, которое ждёт ответа дольше MIN_WAIT секунд, становится событием
«unreach» (строка ⛔ UNREACHABLE). Имя сайта берётся из кэша DNS Windows и из событий движка с тем же адресом;
по имени программа ищет другой адрес (orchestra.address_fallback), а адрес из hosts перепроверяется.

Чтение таблицы и кэша — в platforms/windows; здесь только решение, поэтому оно проверяется тестами без Windows.
"""

from __future__ import annotations

import ipaddress
import os
import threading
import time
from typing import Callable, Iterable
from utils.hidden_errors import hidden_error

__all__ = ["UnansweredWatch", "SYN_SENT", "MIN_WAIT", "start_watch"]

SYN_SENT = 3  # MIB_TCP_STATE_SYN_SENT
# Windows 10 повторяет SYN через 3 и ещё 6 секунд (RTO 3 с): за 7 с без ответа остались хотя бы два SYN, это не
# потеря одного пакета (e2e 2026-12-18: при 4 с одна потеря у Discord и посредника hosts давала ложную строку)
MIN_WAIT = 7.0
REPEAT_AFTER = 600.0  # один адрес — не чаще раза в 10 минут
NETWORK_DOWN = 8  # столько разных адресов молчат сразу — пропала связь, а не закрыт адрес
PORTS = frozenset({80, 443})  # 80: адрес, набранный как http://, тоже (rt.pornhub.com 2026-12-19)

Row = tuple  # (state, remote address, remote port, local port, pid)


def _public(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return ip.is_global


class UnansweredWatch:
    def __init__(
        self,
        *,
        table: Callable[[], Iterable[Row]],
        names_for: Callable[[str], list[str]],
        emit: Callable[[dict], None],
        own_pid: int | None = None,
        process_name: Callable[[int], str] | None = None,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
    ) -> None:
        self._table, self._names_for, self._emit = table, names_for, emit
        self._own_pid = os.getpid() if own_pid is None else own_pid
        self._process_name = process_name or (lambda _pid: "")
        self._clock, self._wall = clock, wall
        self._first: dict[tuple[str, int, int], float] = {}
        self._reported: dict[str, float] = {}

    def scan(self) -> list[dict]:
        now = self._clock()
        current: set[tuple[str, int, int]] = set()
        pids: dict[str, int] = {}
        for state, remote, rport, lport, pid in self._table():
            # проверки самой программы (адреса hosts, запасные адреса) свои молчащие адреса знают и так
            if state != SYN_SENT or rport not in PORTS or pid == self._own_pid or not _public(str(remote)):
                continue
            current.add((str(remote), int(rport), int(lport)))
            pids[str(remote)] = int(pid)
        self._first = {key: self._first.get(key, now) for key in current}
        waiting: dict[tuple[str, int], int] = {}
        for (remote, port, _lport), since in self._first.items():
            if now - since >= MIN_WAIT:
                waiting[(remote, port)] = waiting.get((remote, port), 0) + 1
        if len({remote for remote, _port in waiting}) >= NETWORK_DOWN:
            return []
        events = []
        for (remote, port), count in waiting.items():
            if now - self._reported.get(remote, -1e9) < REPEAT_AFTER:
                continue
            self._reported[remote] = now
            try:
                names = list(self._names_for(remote) or [])
            except Exception:
                hidden_error()
                names = []
            try:
                app = str(self._process_name(pids.get(remote, 0)) or "")
            except Exception:
                hidden_error()
                app = ""
            event = {"t": self._wall(), "ev": "unreach", "pool": "tls", "host": names[0] if names else "",
                     "strategy": "", "ok": 0, "fail": 0, "n": count, "ip": remote, "port": port, "names": names,
                     "app": app}
            events.append(event)
            self._emit(event)
        return events


def start_watch(*, emit: Callable[[dict], None], running: Callable[[], bool], known_names: Callable[[str], list[str]]) -> bool:
    """Фоновый поток наблюдения, пока работает оркестратор. Только Windows; False — не запущен."""
    if os.name != "nt":
        return False
    from platforms.windows.dns_cache import names_for_address
    from platforms.windows.tcp_table import tcp_connections

    def names_for(address: str) -> list[str]:
        names = list(known_names(address) or [])
        try:
            names += [name for name in names_for_address(address) if name.casefold() not in {n.casefold() for n in names}]
        except Exception:
            hidden_error()
        return names

    def process_name(pid: int) -> str:
        from platforms import current as current_platform

        return next((str(name) for p, name in current_platform().processes.list_processes() if int(p) == int(pid)), "")

    watch = UnansweredWatch(table=tcp_connections, names_for=names_for, emit=emit, process_name=process_name)

    def _loop() -> None:
        while running():
            try:
                watch.scan()
            except Exception:
                hidden_error()
            time.sleep(2.0)

    threading.Thread(target=_loop, name="unanswered-watch", daemon=True).start()
    return True
