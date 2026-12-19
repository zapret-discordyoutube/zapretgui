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

__all__ = ["TTL_S", "add", "active"]

TTL_S = 3600


def _read(path: str) -> dict[str, float]:
    found: dict[str, float] = {}
    try:
        with open(path, "r", encoding="ascii", errors="ignore") as f:
            for line in f:
                parts = line.split()
                if len(parts) == 2:
                    try:
                        found[parts[0]] = float(parts[1])
                    except ValueError:
                        continue
    except OSError:
        pass
    return found


def active(path: str, *, now: float | None = None) -> dict[str, float]:
    moment = time.time() if now is None else now
    return {ip: until for ip, until in _read(path).items() if until > moment}


def add(path: str, ip: str, *, now: float | None = None, ttl: float = TTL_S) -> bool:
    """Записать адрес на час; просроченные строки уходят. False — файл не записался."""
    moment = time.time() if now is None else now
    rows = active(path, now=moment)
    rows[str(ip).strip().strip("[]")] = moment + ttl
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="ascii", newline="\n") as f:
            for address, until in sorted(rows.items()):
                f.write(f"{address} {int(until)}\n")
        os.replace(tmp, path)
    except OSError:
        return False
    return True
