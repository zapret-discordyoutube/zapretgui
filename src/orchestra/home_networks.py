# orchestra/home_networks.py
"""Сети российских сервисов (lists/ipset-ru-white.txt): что в файле и есть ли в нём адрес.

Файл собирает и обновляет при каждой сборке build_zapret/ru_white_ipset.py; движок читает его сам (home_ipset=),
новый сайт на этих сетях он сначала пробует без обхода. Здесь — только чтение для страницы «Белый список»: сводка
(сколько сетей, когда обновлено, откуда) и проверка адреса или имени сайта.
"""

from __future__ import annotations

import bisect
import ipaddress
import socket
from dataclasses import dataclass, field
from pathlib import Path

FILE_NAME = "ipset-ru-white.txt"


@dataclass
class HomeSummary:
    v4: int = 0
    v6: int = 0
    updated: str = ""
    sources: list[tuple[str, int]] = field(default_factory=list)
    found: bool = False


@dataclass
class HomeSet:
    starts: dict[int, list[int]] = field(default_factory=dict)
    ends: dict[int, list[int]] = field(default_factory=dict)

    def contains(self, address: str) -> bool:
        try:
            ip = ipaddress.ip_address(address.strip().strip("[]"))
        except ValueError:
            return False
        starts, ends = self.starts.get(ip.version, []), self.ends.get(ip.version, [])
        i = bisect.bisect_right(starts, int(ip)) - 1
        return i >= 0 and int(ip) <= ends[i]


def summary(path: Path) -> HomeSummary:
    result = HomeSummary()
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return result
    result.found = True
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("# updated:"):
            result.updated = line.split(":", 1)[1].strip()
        elif line.startswith("# source:"):
            label, _, count = line.split(":", 1)[1].strip().rpartition(":")
            try:
                result.sources.append((label.strip(), int(count)))
            except ValueError:
                result.sources.append((line.split(":", 1)[1].strip(), 0))
        elif line and not line.startswith("#"):
            if ":" in line:
                result.v6 += 1
            else:
                result.v4 += 1
    return result


def load(path: Path) -> HomeSet:
    ranges: dict[int, list[tuple[int, int]]] = {4: [], 6: []}
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for line in lines:
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        try:
            net = ipaddress.ip_network(line, strict=False)
        except ValueError:
            continue
        ranges[net.version].append((int(net.network_address), int(net.broadcast_address)))
    home = HomeSet()
    for version, items in ranges.items():
        items.sort()
        merged: list[list[int]] = []
        for lo, hi in items:
            if merged and lo <= merged[-1][1] + 1:
                merged[-1][1] = max(merged[-1][1], hi)
            else:
                merged.append([lo, hi])
        home.starts[version] = [lo for lo, _hi in merged]
        home.ends[version] = [hi for _lo, hi in merged]
    return home


def check(home: HomeSet, query: str, resolve=socket.getaddrinfo) -> list[tuple[str, bool]]:
    """(адрес, в списке ли) для адреса или имени сайта; имя разрешается системным DNS."""
    query = query.strip().lower()
    for prefix in ("https://", "http://"):
        if query.startswith(prefix):
            query = query[len(prefix):]
    query = query.split("/", 1)[0]
    if not query:
        return []
    try:
        ipaddress.ip_address(query.strip("[]"))
        return [(query.strip("[]"), home.contains(query))]
    except ValueError:
        pass
    try:
        infos = resolve(query, 443, proto=socket.IPPROTO_TCP)
    except OSError:
        return []
    seen: list[str] = []
    for info in infos:
        address = str(info[4][0])
        if address not in seen:
            seen.append(address)
    return [(address, home.contains(address)) for address in seen]
