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


def test_only_the_newest_pairs_go_to_the_engine(tmp_path):
    # auto reports 2026-12-21: 24 pairs overflowed the WinDivert filter (error 87); win10: 20 opened, 24 did not
    path = str(tmp_path / "redirects.json")
    for i in range(1, 25):
        ar.add(path, f"203.0.113.{i}", f"198.51.100.{i}", now=i)
    pairs = ar.active(path, now=100)
    assert len(pairs) == ar.MAX_PAIRS
    assert {bad for bad, _good in pairs} == {f"203.0.113.{i}" for i in range(25 - ar.MAX_PAIRS, 25)}


def test_a_refused_filter_starts_the_next_attempt_without_redirects(tmp_path):
    from orchestra.orchestra_runner import OrchestraRunner

    runner = OrchestraRunner.__new__(OrchestraRunner)
    runner.data_path = str(tmp_path)
    runner.user_lua_path = str(tmp_path / "lua")
    ar.add(runner._redirects_path(), "66.254.114.41", "66.254.114.40")
    runner.last_exit_info = {"recent_output": ["redirect: 1 closed address(es) rewritten",
                                               "windivert: error opening filter: The parameter is incorrect."]}
    assert runner._redirect_filter_line()
    runner._refuse_redirects_if_filter_refused()
    assert runner._redirect_filter_line() == ""
    assert "WN_REDIRECT" not in runner._engine_env()
    # окно после wssize возвращает движок: без этого видео с открытого сервера шло 32 КБ/с
    assert runner._engine_env()["WN_WINDOW"] == "1"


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


def test_a_folder_with_spaces_and_brackets_stays_one_argument(tmp_path):
    # auto report of 22.0.1.88: «could not read 'E:/Program'», the orchestrator did not start at all
    import shlex

    from orchestra.orchestra_runner import OrchestraRunner

    runner = OrchestraRunner.__new__(OrchestraRunner)
    runner.data_path = str(tmp_path)
    runner.user_lua_path = str(tmp_path / "Program Files (x86)" / "lua")
    ar.add(runner._redirects_path(), "66.254.114.41", "66.254.114.40")
    parts = shlex.split(runner._redirect_filter_line())
    assert len(parts) == 1 and parts[0].endswith("Program Files (x86)/lua/redirect.filter.txt")


def test_the_start_failure_repeats_what_the_engine_said():
    from orchestra.orchestra_runner import OrchestraRunner

    runner = OrchestraRunner.__new__(OrchestraRunner)
    runner._recent_output_lines = ["we have 10 user defined desync profile(s) and default low priority profile 0",
                                   "could not read 'E:/Program'"]
    assert "could not read 'E:/Program'" in runner._guess_start_failure_reason(1)
