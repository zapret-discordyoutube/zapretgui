"""Адреса, закрытые по IP, для движка: на них оркестратор не перебирает стратегии.

Программа признаёт адрес закрытым только пробой по уровням (orchestra.address_fallback.probe_address: подключение
молчит дважды и ещё раз после паузы, а контрольные адреса отвечают). Ни одна стратегия такой адрес не откроет, а
перебор только тратит стратегии и пишет в журнал неудачи (владелец 2026-12-20: у пользователя с xray проверки DNS
потратили 333 стратегии на один закрытый адрес). Файл — строки «адрес до-какого-времени (секунды эпохи)»; движок
перечитывает его, когда файл меняется (closed_ips= в строке orchestra). Строка живёт час: потом адрес снова
пробуется обычным порядком, и если он всё ещё закрыт, проба запишет его опять.
"""

from __future__ import annotations

import os
import time

__all__ = ["RECHECK_S", "TTL_S", "add", "active", "remove", "reopened"]

TTL_S = 3600
# закрытые адреса перепроверяются так часто: сбой маршрута тоже выглядит закрытым адресом (ПК владельца
# 2026-12-20 02:10: три адреса GitHub не отвечали ни на подключение, ни на пинг больше 15 секунд, через пять минут
# отвечали оба) — такой адрес не должен час жить без стратегий
RECHECK_S = 120


TLS = "tls"  # третье поле строки: подключение адрес принимает, а TLS к нему режут целиком (движок поле не читает)


def _read_rows(path: str) -> dict[str, tuple[float, str]]:
    found: dict[str, tuple[float, str]] = {}
    try:
        with open(path, "r", encoding="ascii", errors="ignore") as f:
            for line in f:
                parts = line.split()
                if len(parts) in (2, 3):
                    try:
                        found[parts[0]] = (float(parts[1]), parts[2] if len(parts) == 3 else "")
                    except ValueError:
                        continue
    except OSError:
        pass
    return found


def _read(path: str) -> dict[str, float]:
    return {ip: until for ip, (until, _kind) in _read_rows(path).items()}


def _write(path: str, rows: dict[str, tuple[float, str]]) -> bool:
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="ascii", newline="\n") as f:
            for address, (until, kind) in sorted(rows.items()):
                f.write(f"{address} {int(until)}" + (f" {kind}" if kind else "") + "\n")
        os.replace(tmp, path)
    except OSError:
        return False
    return True


def active(path: str, *, now: float | None = None) -> dict[str, float]:
    moment = time.time() if now is None else now
    return {ip: until for ip, until in _read(path).items() if until > moment}


def add(path: str, ip: str, *, now: float | None = None, ttl: float = TTL_S, tls: bool = False) -> bool:
    """Записать адрес на час; просроченные строки уходят. tls — закрыт не сам адрес, а TLS к нему (проверяется
    рукопожатием, а не подключением). False — файл не записался."""
    moment = time.time() if now is None else now
    rows = {ip_: row for ip_, row in _read_rows(path).items() if row[0] > moment}
    rows[str(ip).strip().strip("[]")] = (moment + ttl, TLS if tls else "")
    return _write(path, rows)


def remove(path: str, ips) -> bool:
    """Убрать адреса из списка (они снова отвечают). False — файл не записался."""
    drop = {str(ip).strip().strip("[]") for ip in ips}
    moment = time.time()
    return _write(path, {ip: row for ip, row in _read_rows(path).items() if row[0] > moment and ip not in drop})


def reopened(path: str, *, connect=None, timeout: float = 3.0, port: int = 443, tls_answers=None) -> list[str]:
    """Адреса списка, которые снова отвечают (движок не трогает их соединения: проверка честная): закрытые по IP —
    принимают подключение; с закрытым TLS — отвечают на рукопожатие с чужим именем (хотя бы отказом)."""
    import socket

    if connect is None:
        def connect(address, wait):
            return socket.create_connection(address, timeout=wait)
    if tls_answers is None:
        def tls_answers(ip: str) -> bool:
            from orchestra.address_fallback import _neutral_tls

            return _neutral_tls(ip, port, timeout + 1.0, connect) != "silent"
    moment = time.time()
    found = []
    for ip, (until, kind) in _read_rows(path).items():
        if until <= moment:
            continue
        if kind == TLS:
            if tls_answers(ip):
                found.append(ip)
            continue
        try:
            with connect((ip, port), timeout):
                found.append(ip)
        except (OSError, ValueError):
            continue
    return found
