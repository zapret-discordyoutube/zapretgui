"""Повторная удача той же стратегии на том же сайте пишется в журнал раз в 10 минут (журнал владельца 2026-12-21:
1417 из 3136 строк — пробы Tailscale к своим серверам)."""

from __future__ import annotations

from orchestra.orchestra_runner import REPEAT_SUCCESS_QUIET_S, OrchestraRunner


def _runner():
    runner = OrchestraRunner.__new__(OrchestraRunner)
    return runner


def test_repeats_are_quiet_and_a_change_is_written():
    runner = _runner()
    ok = {"ev": "success", "pool": "stun", "host": "172.237.61.0/24", "strategy": "s1", "app": "tailscaled.exe"}
    assert runner._repeat_success(ok, now=0.0) is False          # first: written
    assert runner._repeat_success(ok, now=60.0) is True          # the same within 10 min: quiet
    assert runner._repeat_success({**ok, "strategy": "s2"}, now=61.0) is False   # another strategy: written
    assert runner._repeat_success(ok, now=REPEAT_SUCCESS_QUIET_S + 1) is False  # after 10 min: written again
    runner._forget_success({"pool": "stun", "host": "172.237.61.0/24"})         # a failure in between
    assert runner._repeat_success(ok, now=REPEAT_SUCCESS_QUIET_S + 2) is False
