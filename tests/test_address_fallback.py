"""Другой адрес сайта, когда провайдер закрыл его адрес (владелец 2026-12-18: playtester.io на 216.150.1.1)."""

from __future__ import annotations

from datetime import datetime, timedelta

from hosts import address_fallback_block as block
from hosts.hosts_blocks import BLOCK_ADDRESS_FALLBACK, parse_hosts_blocks
from orchestra.address_fallback import Fallback, apply_fallback, find_alternative


def test_search_takes_the_dns_answer_that_answers_and_skips_the_closed_address():
    probed = []

    found = find_alternative(
        "playtester.io",
        "216.150.1.1",
        resolve=lambda host: ["216.150.1.1", "76.76.21.21", "2a00::1"],
        neighbours=lambda known: ["216.150.1.2"],
        sweep=lambda ips: {ip: 10.0 for ip in ips if ip != "216.150.1.2"},
        probe=lambda ip, host: probed.append(ip) or ip == "76.76.21.21",
    )
    assert found == Fallback("playtester.io", "216.150.1.1", "76.76.21.21", 1)
    assert "216.150.1.1" not in probed and "2a00::1" not in probed


def test_nothing_alive_means_no_fallback():
    found = find_alternative(
        "x.io", "1.2.3.4", resolve=lambda host: ["1.2.3.5"], neighbours=lambda known: [],
        sweep=lambda ips: {ip: 5.0 for ip in ips}, probe=lambda ip, host: False,
    )
    assert found.ip == "" and found.tried == 1
    assert not apply_fallback(found, write=lambda *a: True, flush=lambda: None)


def test_block_lives_a_day_and_keeps_other_lines():
    content = "127.0.0.1 localhost\n"
    store = {"text": content}
    now = datetime(2026, 12, 18, 21, 0)
    ok = block.set_entry("playtester.io", "76.76.21.21", now=now,
                         read_hosts_file=lambda: store["text"], write_hosts_file=lambda text: store.update(text=text) or True)
    assert ok
    text = store["text"]
    assert text.startswith("127.0.0.1 localhost\n")
    assert block.BLOCK_BEGIN in text and "76.76.21.21 playtester.io # until 2026-12-19T21:00" in text
    assert block.entries(text) == {"playtester.io": ("76.76.21.21", now + timedelta(hours=24))}
    # the hosts page knows whose lines these are
    assert any(item.kind == BLOCK_ADDRESS_FALLBACK and item.count == 1 for item in parse_hosts_blocks(text))
    # a day later the line goes by itself, and so does the empty block
    block.drop_expired(now=now + timedelta(hours=25),
                       read_hosts_file=lambda: store["text"], write_hosts_file=lambda text: store.update(text=text) or True)
    assert block.BLOCK_BEGIN not in store["text"] and "localhost" in store["text"]
