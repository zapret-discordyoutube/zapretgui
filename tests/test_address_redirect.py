"""Подмена закрытого адреса рабочим в движке (владелец 2026-12-19: rt.pornhub.org на закрытом 66.254.114.41)."""

from __future__ import annotations

import threading

from orchestra import address_redirect as ar


def test_pairs_live_a_day_and_only_ipv4(tmp_path):
    path = str(tmp_path / "redirects.json")
    assert ar.add(path, "66.254.114.41", "66.254.114.40", now=0)
    assert not ar.add(path, "66.254.114.41", "66.254.114.40", now=10)      # the same pair: no restart
    assert ar.add(path, "66.254.114.41", "66.254.114.42", now=20)          # another working address
    assert not ar.add(path, "2a00::1", "2a00::2", now=0)
    assert ar.active(path, now=100) == [("66.254.114.41", "66.254.114.42")]
    assert ar.active(path, now=ar.TTL_S + 100) == []


def test_engine_gets_the_pairs_and_the_filter_part():
    pairs = [("66.254.114.41", "66.254.114.40"), ("1.2.3.4", "1.2.3.5")]
    assert ar.env_value(pairs) == "66.254.114.41>66.254.114.40;1.2.3.4>1.2.3.5"
    assert ar.filter_text(pairs) == "ip.DstAddr==66.254.114.41 or ip.SrcAddr==66.254.114.40 or ip.DstAddr==1.2.3.4 or ip.SrcAddr==1.2.3.5"


def test_runner_puts_the_filter_line_first_and_the_pairs_in_the_environment(tmp_path):
    from types import SimpleNamespace

    from orchestra.orchestra_runner import OrchestraRunner

    runner = OrchestraRunner.__new__(OrchestraRunner)
    runner.data_path = str(tmp_path)
    runner.user_lua_path = str(tmp_path / "lua")
    runner.runtime_config_path = str(tmp_path / "lua" / "orchestra.txt")
    runner.build_config = lambda: SimpleNamespace(text="--wf-tcp-out=443\n--new\n")
    runner.last_config_problems = []
    runner.keep_debug_file = False
    runner.current_log_id = ""
    ar.add(runner._redirects_path(), "66.254.114.41", "66.254.114.40")
    text = open(runner._write_runtime_config(), encoding="utf-8").read()
    assert text.startswith("--wf-raw-part=@") and "redirect.filter.txt" in text.splitlines()[0]
    assert runner._engine_env()["WN_REDIRECT"] == "66.254.114.41>66.254.114.40"
