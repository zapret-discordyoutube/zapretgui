"""Чужие строки hosts «0.0.0.0 сайт», закрывающие заблокированные сайты (hosts.foreign_blocks, 2026-12-19)."""

from __future__ import annotations

import json
from unittest.mock import Mock

from hosts import foreign_blocks as fb

HOSTS = """# Copyright (c) 1993-2009 Microsoft Corp.
127.0.0.1 localhost
# >>> zapretgui:hosts managed begin >>>
0.0.0.0 porno365.team
# <<< zapretgui:hosts managed end <<<
88.210.52.47 zapret-tracker.duckdns.org
0.0.0.0 xvideos.com
# porno365.plus
0.0.0.0 porno365.plus
0.0.0.0 my.porno365x.wiki
0.0.0.0 doubleclick.net
127.0.0.1 chaturbate.com ads.example.com
# --- Telegram Proxy (auto-managed by Zapret 2 GUI) ---
0.0.0.0 rusoska.com

1.2.3.4 porno365.sexy
"""

LISTED = {"xvideos.com", "porno365.plus", "porno365x.wiki", "chaturbate.com", "rusoska.com", "porno365.team", "porno365.sexy"}


def _wanted(name: str) -> bool:
    parts = name.split(".")
    return any(".".join(parts[i:]) in LISTED for i in range(len(parts) - 1))


def test_finds_only_foreign_sinks_of_listed_sites():
    sinks = fb.find_sinks(HOSTS, _wanted)
    assert [s.name for s in sinks] == ["xvideos.com", "porno365.plus", "my.porno365x.wiki", "chaturbate.com"]
    assert sinks[0].line == 7 and sinks[0].address == "0.0.0.0"
    assert sinks[-1].address == "127.0.0.1"
    # ни блок программы, ни блок Telegram Proxy, ни реклама, ни настоящий адрес, ни localhost не называются
    names = {s.name for s in sinks}
    assert not names & {"porno365.team", "rusoska.com", "doubleclick.net", "porno365.sexy", "localhost"}


def test_list_matcher_reads_the_first_folder_that_has_the_file(tmp_path):
    first, second = tmp_path / "lists", tmp_path / "base"
    first.mkdir()
    second.mkdir()
    (first / "russia-blacklist.txt").write_text("porno365.plus\n# comment\n*.cdnx365.com\n", encoding="utf-8")
    (second / "russia-blacklist.txt").write_text("ignored.com\n", encoding="utf-8")
    (second / "porn.txt").write_text("xvideos.com\n", encoding="utf-8")
    wanted = fb.list_matcher([first, second])
    assert wanted("porno365.plus") and wanted("img.cdnx365.com") and wanted("xvideos.com")
    assert not wanted("ignored.com") and not wanted("com") and not wanted("doubleclick.net")


def test_drop_names_removes_only_the_named_entries():
    text = HOSTS.replace("\n", "\r\n")
    new_text, removed = fb.drop_names(text, ["porno365.plus", "chaturbate.com", "porno365.team", "rusoska.com"])
    assert removed == ["0.0.0.0 porno365.plus", "127.0.0.1 chaturbate.com"]
    assert "0.0.0.0 porno365.plus" not in new_text
    assert "127.0.0.1 ads.example.com" in new_text  # соседнее имя строки остаётся
    assert "0.0.0.0 xvideos.com" in new_text and "0.0.0.0 doubleclick.net" in new_text
    assert "0.0.0.0 porno365.team" in new_text and "0.0.0.0 rusoska.com" in new_text  # блоки не трогаются
    assert new_text.endswith("\r\n") and "\r\n" in new_text


def test_unblock_writes_flushes_and_reports():
    write, flush = Mock(return_value=True), Mock()
    ok, text, buttons = fb.unblock(["xvideos.com"], read=lambda: HOSTS, write=write, flush=flush)
    assert ok and "Убрано строк: 1" in text and buttons == []
    assert "xvideos.com" not in write.call_args.args[0]
    flush.assert_called_once()
    ok, text, _ = fb.unblock(["nothing.example"], read=lambda: HOSTS, write=write, flush=flush)
    assert ok and "уже нет" in text and write.call_count == 1
    ok, text, _ = fb.unblock(["xvideos.com"], read=lambda: HOSTS, write=Mock(return_value=False), flush=flush)
    assert not ok and "не записался" in text


def test_notification_names_the_sites_and_offers_both_buttons():
    sinks = fb.find_sinks(HOSTS, _wanted)
    note = fb.notification_for(sinks)
    assert note["level"] == "warning" and "xvideos.com" in note["content"] and "Оставить" in note["content"]
    kinds = [(b["kind"], b["value"]) for b in note["buttons"]]
    assert kinds[0] == (fb.ACTION_UNBLOCK, "xvideos.com,porno365.plus,my.porno365x.wiki,chaturbate.com")
    assert kinds[1][0] == fb.ACTION_KEEP and kinds[1][1] == fb._signature(sinks)
    assert fb.notification_for([]) is None
    assert "ERR_NAME_NOT_RESOLVED" in fb.log_text(sinks) and fb.log_text([]) == ""


def test_kept_set_is_not_shown_again_but_a_new_one_is(tmp_path, monkeypatch):
    sinks = fb.find_sinks(HOSTS, _wanted)
    monkeypatch.setattr(fb, "_kept_path", lambda: tmp_path / "kept.json")
    monkeypatch.setattr(fb, "scan", lambda: sinks)
    levels: list[str] = []
    monkeypatch.setattr("log.log.log", lambda _text, level="INFO": levels.append(level))
    assert fb.startup_notification() is not None
    assert fb.keep(fb._signature(sinks))
    assert json.loads((tmp_path / "kept.json").read_text())["signature"] == fb._signature(sinks)
    assert fb.startup_notification() is None
    assert levels == ["⚠ WARNING", "INFO"]  # a decision of the person is no trouble
    monkeypatch.setattr(fb, "scan", lambda: sinks[:2])
    assert fb.startup_notification() is not None


def test_notification_buttons_reach_the_window_request():
    from ui.window_notification_actions import WindowNotificationActionHandler

    request = Mock()
    handler = WindowNotificationActionHandler(
        notify=Mock(), runtime_actions=Mock(), show_page=Mock(), open_url=Mock(), request_disable_proxy=Mock(),
        request_disable_kaspersky_warning=Mock(), request_disable_telega_warning=Mock(),
        request_windivert_autofix=Mock(), request_windows_server_wlanapi_install=Mock(),
        request_launch_conflict_action=Mock(), request_hosts_foreign=request,
    )
    handler.build_action_callback({"kind": fb.ACTION_UNBLOCK, "value": "xvideos.com"}, "bar")()
    handler.build_action_callback({"kind": fb.ACTION_KEEP, "value": "abc"}, "bar")()
    assert request.call_args_list[0].args == (fb.ACTION_UNBLOCK, "xvideos.com", "bar")
    assert request.call_args_list[1].args == (fb.ACTION_KEEP, "abc", "bar")
