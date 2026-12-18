"""Встроенные пресеты не берут в фильтр протоколы домашней сети (владелец 2026-12-19: «чтобы не падал интернет»).

DHCP 67-68 в фильтре WinDivert не давал Windows продлить адрес: ночью роутер отказывал в старом, и компьютер
оставался без сети (доказано записью пакетов на ПК владельца). NetBIOS, DHCPv6, SSDP, mDNS и LLMNR работают только
внутри домашней сети: обходить там нечего, а путь через драйвер им только мешает. DNS 53 остаётся: на нём
оркестратор отбрасывает подменённые ответы.
"""

from __future__ import annotations

import re
from pathlib import Path

PRESETS = Path(__file__).resolve().parents[1] / "src" / "presets" / "builtin"
LOCAL_UDP = {67: "DHCP", 68: "DHCP", 137: "NetBIOS", 138: "NetBIOS", 546: "DHCPv6", 547: "DHCPv6",
             1900: "SSDP", 5353: "mDNS", 5355: "LLMNR"}
_LINE = re.compile(r"^--(wf-udp(?:-out|-in)?)=(.*)$")


def _covered(spec: str) -> set[int]:
    found: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if "-" in part:
            low, _, high = part.partition("-")
            if low.isdigit() and high.isdigit():
                found.update(port for port in LOCAL_UDP if int(low) <= port <= int(high))
        elif part.isdigit() and int(part) in LOCAL_UDP:
            found.add(int(part))
    return found


def test_no_builtin_preset_filters_home_network_udp():
    files = sorted(PRESETS.glob("*/*.txt"))
    assert len(files) > 100
    bad = []
    for path in files:
        for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            match = _LINE.match(line.strip())
            if match:
                ports = _covered(match.group(2))
                if ports:
                    names = ", ".join(f"{port} {LOCAL_UDP[port]}" for port in sorted(ports))
                    bad.append(f"{path.parent.name}/{path.name}:{number}: {names}")
    assert bad == [], "\n".join(bad[:20])


def test_dns_stays_in_the_filter_where_it_was():
    assert not _covered("53") and _covered("1-65535") == set(LOCAL_UDP)
