"""Приговор оркестратора посреднику hosts (e2e 2026-12-18: GeoHide 193.233.112.67 держал 40 сайтов)."""

from __future__ import annotations

from hosts import engine_verdicts as ev
from hosts.address_probe import DEAD, UNKNOWN, Probe


def test_a_condemned_pair_lives_six_hours_and_covers_the_names_of_the_site():
    ev.clear()
    ev.condemn("193.233.112.67", "users.wix.com", now=0)
    assert ev.is_condemned("193.233.112.67", "wix.com", now=10)
    assert ev.is_condemned("193.233.112.67", "static.wix.com", now=10)
    assert not ev.is_condemned("193.233.112.67", "chatgpt.com", now=10)
    assert not ev.is_condemned("193.233.112.67", "wix.com", now=ev.HOLD_SECONDS + 1)


def test_three_sites_condemn_the_whole_address():
    ev.clear()
    for host in ("amd.com", "avast.com", "lego.com"):
        ev.condemn("193.233.112.67", host, now=0)
    assert ev.is_condemned("193.233.112.67", "chatgpt.com", now=10)


def test_probe_unknown_becomes_dead_for_a_condemned_relay():
    from hosts import address_engine

    ev.clear()
    ev.condemn("193.233.112.67", "amd.com")
    units = {("s", "p", "amd.com", "193.233.112.67"): ("193.233.112.67", "amd.com", ""),
             ("s", "p", "chatgpt.com", "193.233.112.67"): ("193.233.112.67", "chatgpt.com", "")}
    verdicts = address_engine._probe_all(units, lambda address, host, front: Probe(UNKNOWN, reason="нет ответа"))
    assert verdicts[("s", "p", "amd.com", "193.233.112.67")].verdict == DEAD
    assert verdicts[("s", "p", "chatgpt.com", "193.233.112.67")].verdict == UNKNOWN
    ev.clear()
