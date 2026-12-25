"""look, open, fix: what the page of the look, the links and the notifications do, given as commands."""

from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication  # noqa: E402

from app.feature_facades.appearance import AppearanceFeature  # noqa: E402
from cli.bus import CommandBus  # noqa: E402
from cli.core_port import CliCore  # noqa: E402
from cli.dispatcher import Dispatcher  # noqa: E402

_KEPT = {"app": QApplication.instance() or QApplication([])}


@pytest.fixture(autouse=True)
def _any_thread(monkeypatch):
    monkeypatch.setattr("core.background.ui_thread_guard.ensure_background_thread", lambda _what: None)


def _bus(*, premium: bool = False, **sections) -> CommandBus:
    state = SimpleNamespace(post_to_ui_thread=lambda action: action(), snapshot=lambda: SimpleNamespace(subscription_is_premium=premium))
    return CommandBus(Dispatcher(CliCore(**{"presets": None, "profile": None, "runtime": None, "ui_state": state, **sections})))


def _outside(bus, *words) -> dict:
    code, text = bus.dispatcher.execute([*words, "--json"])
    answer = json.loads(text)
    assert answer["code"] == code
    return answer


# ---- look


@pytest.fixture
def look(monkeypatch):
    """The real feature over a storage in memory."""
    import settings.appearance as appearance

    saved: list = []
    monkeypatch.setattr(appearance, "save_appearance", lambda action, value=None: saved.append((action, value)) or "plan")
    feature = AppearanceFeature()
    shown: list = []
    feature.follow(lambda action, value: shown.append((action, value)))
    return SimpleNamespace(feature=feature, saved=saved, shown=shown)


def test_a_change_from_outside_is_saved_and_shown(look) -> None:
    bus = _bus(appearance=look.feature)
    assert _outside(bus, "look", "set", "theme", "light")["ok"]
    assert _outside(bus, "look", "set", "opacity", "70")["data"]["value"] == 70
    assert look.saved == look.shown == [("display_mode", "light"), ("window_opacity", 70)]


def test_the_page_saves_by_the_same_command_and_shows_its_change_itself(look) -> None:
    from ui.section_commands import AppearanceCommands

    page = AppearanceCommands(_bus(appearance=look.feature), look.feature)
    said: list = []
    worker = page.create_appearance_save_worker(3, action="window_opacity", value=64)
    worker.completed.connect(lambda _id, action, result, _context: said.append((action, result)))
    worker.run()
    assert said == [("window_opacity", "plan")] and look.saved == [("window_opacity", 64)] and look.shown == []


@pytest.mark.parametrize("words", (("theme", "pink"), ("opacity", "101"), ("opacity", "-1"), ("accent", "red"), ("animations", "maybe"), ("nothing", "on"), ("theme",)))
def test_a_wrong_value_changes_nothing(look, words) -> None:
    assert _outside(_bus(appearance=look.feature), "look", "set", *words)["code"] == 2
    assert look.saved == []


def test_a_paid_look_needs_premium_and_a_dark_background_brings_the_dark_theme(look) -> None:
    refused = _outside(_bus(appearance=look.feature), "look", "set", "background", "amoled")
    assert refused["code"] == 1 and "Premium" in refused["message"] and look.saved == []
    assert _outside(_bus(appearance=look.feature), "look", "set", "garland", "off")["ok"], "switching off is free"
    look.saved.clear()
    assert _outside(_bus(appearance=look.feature, premium=True), "look", "set", "background", "amoled")["ok"]
    assert look.saved == [("background_preset", "amoled"), ("display_mode", "dark")]


def test_every_saved_setting_of_the_look_has_a_word() -> None:
    from cli.commands.look import LOOK
    from settings.appearance import _SAVE_BY_ACTION

    assert {action for action, _about in LOOK.values()} == {*_SAVE_BY_ACTION, "accent_color", "animations_enabled"}


# ---- open


def test_a_place_opens_by_its_name_and_a_failure_is_told(monkeypatch) -> None:
    opened: list = []
    monkeypatch.setattr("about.commands.webbrowser.open", opened.append)
    bus = _bus()
    assert _outside(bus, "open", "mastodon")["ok"] and opened == ["https://mastodon.social/@zapret"]
    names = {row["name"] for row in _outside(bus, "open", "list")["data"]["places"]}
    assert {"wiki", "logs", "folder", "premium-bot"} <= names
    assert _outside(bus, "open", "nothing")["code"] == 2

    def _broken(_url):
        raise OSError("no browser")

    monkeypatch.setattr("about.commands.webbrowser.open", _broken)
    failed = _outside(bus, "open", "mastodon")
    assert failed["code"] == 1 and "no browser" in failed["message"]


def test_only_a_web_page_opens_from_outside(monkeypatch) -> None:
    opened: list = []
    monkeypatch.setattr("app.external_commands.webbrowser.open", opened.append)
    bus = _bus()
    for url in ("file:///C:/Windows/System32/calc.exe", "calc.exe", "javascript:alert(1)"):
        assert _outside(bus, "open", "url", url)["code"] == 2
    assert opened == []
    assert _outside(bus, "open", "url", "https://example.org/x")["ok"] and opened == ["https://example.org/x"]


def test_every_button_of_the_help_names_a_real_place() -> None:
    from about.links import PLACES
    from ui.page_deps.system import ABOUT_PLACES

    assert set(ABOUT_PLACES.values()) <= set(PLACES)


# ---- fix


def test_a_repair_of_a_notification_is_the_same_as_from_outside(monkeypatch) -> None:
    from ui.section_commands import NoticeCommands

    calls: list = []
    monkeypatch.setattr("startup.check_start._disable_proxy", lambda: calls.append("proxy") or (True, "Прокси выключен."))
    runtime = SimpleNamespace(
        execute_windivert_autofix=lambda action: calls.append(action) or (action != "enable_bfe", "текст"),
        close_foreign_winws=lambda pids: calls.append(("close", pids)) or (True, "Закрыто: x.", []),
        start=lambda **kwargs: calls.append(kwargs) or True,
        cancel_start_after_conflict_prompt=lambda request: calls.append(("cancel", request)) or True,
        prepare_launch_conflict_resolution=lambda request, *, close_conflicts: calls.append((request, close_conflicts)) or (True, ""),
    )
    bus = _bus(runtime=runtime)
    notice = NoticeCommands(bus)
    assert notice.disable_proxy() == (True, "Прокси выключен.") and _outside(bus, "fix", "proxy")["ok"]
    assert notice.execute_windivert_autofix("enable_bfe") == (False, "текст"), "the window tells the failure itself"
    assert _outside(bus, "fix", "driver", "firewall-service")["code"] == 1 and _outside(bus, "fix", "driver")["code"] == 2
    assert notice.close_foreign_winws("12,13")[0] and _outside(bus, "fix", "foreign-winws")["ok"]
    assert notice.start_dpi() and notice.cancel_start_after_conflict_prompt(5)
    assert notice.prepare_launch_conflict_resolution(5, close_conflicts=True) == (True, "")
    assert calls == [
        "proxy", "proxy", "enable_bfe", "enable_bfe", ("close", "12,13"), ("close", ""), {"skip_conflict_prompt": True}, ("cancel", 5), (5, True),
    ]


def test_foreign_lines_of_hosts_are_found_when_nobody_named_them(monkeypatch) -> None:
    from hosts import foreign_blocks

    gone: list = []
    monkeypatch.setattr(foreign_blocks, "scan", lambda: [SimpleNamespace(name="b.com"), SimpleNamespace(name="a.com"), SimpleNamespace(name="a.com")])
    monkeypatch.setattr(foreign_blocks, "unblock", lambda names: gone.append(list(names)) or (True, "Убрано.", []))
    bus = _bus()
    assert _outside(bus, "fix", "hosts-lines")["data"]["names"] == ["a.com", "b.com"] and gone == [["a.com", "b.com"]]
    monkeypatch.setattr(foreign_blocks, "scan", lambda: [])
    assert _outside(bus, "fix", "hosts-lines")["ok"] and len(gone) == 1


def test_the_button_of_the_caches_and_its_note(monkeypatch) -> None:
    from hosts import youtube_cache_block
    from ui import given_commands

    closed: list = []
    monkeypatch.setattr(youtube_cache_block, "block_groups", lambda groups: closed.append(groups) or (True, "Закрыты."))
    monkeypatch.setattr(given_commands, "_given", _bus())
    assert given_commands.press("fix youtube-caches", ["close", "msk", "spb"])[:2] == (True, "Закрыты.")
    assert closed == [["msk", "spb"]]
    assert _outside(_bus(), "fix", "youtube-caches", "close")["code"] == 2


def test_damaged_files_start_the_installer() -> None:
    report = SimpleNamespace(checked=True, ok=False, missing=("a.exe",), corrupted=())
    updater = SimpleNamespace(check_installation_integrity=lambda *, deep: report, repair_installation=lambda _report: SimpleNamespace(started=True, reason=""))
    answer = _outside(_bus(updater=updater), "fix", "files")
    assert answer["ok"] and answer["data"] == {"checked": True, "missing": ["a.exe"], "corrupted": [], "repair_started": True}
    report.ok = True
    assert _outside(_bus(updater=updater), "fix", "files")["data"]["repair_started"] is False


def test_the_switch_of_discord_is_one_setting_for_the_tray_the_pages_and_the_console(monkeypatch) -> None:
    from discord import discord_restart
    from settings.ui.settings_commands import ProgramSettingsCommands

    stored = {"on": True}
    monkeypatch.setattr(discord_restart, "get_discord_restart_setting", lambda default=True: stored["on"])
    monkeypatch.setattr(discord_restart, "set_discord_restart_setting", lambda on: stored.update(on=on) or True)
    program = SimpleNamespace(load_program_settings_snapshot=lambda: object(), publish_program_settings_snapshot=lambda _snapshot: True)
    bus = _bus(program_settings=program)
    assert ProgramSettingsCommands(bus).save_program_setting("discord_restart", False) is True and stored["on"] is False
    assert _outside(bus, "settings", "set", "restart-discord", "on")["data"] == {"name": "restart-discord", "value": True}


def test_a_long_command_is_in_the_journal_from_its_beginning(monkeypatch) -> None:
    lines: list = []
    monkeypatch.setattr("cli.dispatcher.log", lambda text, _level="INFO": lines.append(text))
    seen: list = []
    dns = SimpleNamespace(run_server_check=lambda **_hooks: seen.extend(lines) or (_ for _ in ()).throw(RuntimeError("the program died")))
    assert _outside(_bus(dns=dns), "dns", "servers")["code"] == 1
    assert len(seen) == 1 and "«dns servers --json»: началась" in seen[0]


# ---- the past checks


def test_the_report_of_a_past_check_is_told_newest_first() -> None:
    from diagnostics.history import blockcheck_entry

    report = {
        "title": "Все сайты", "scope": "all", "problems": [{"level": "fail", "title": "Провайдер закрыл Discord", "text": "Провайдер закрыл Discord."}],
        "services": [{"key": "discord", "label": "Discord", "level": "fail", "opens": False, "headline": "соединение рвут"}, {"key": "ya", "label": "Яндекс", "level": "ok", "opens": True, "headline": ""}],
    }
    runs = tuple(blockcheck_entry(report, log_file=name) for name in ("old.json", "new.json"))
    blockcheck = SimpleNamespace(
        load_page_initial_state=lambda: SimpleNamespace(check_history=runs), load_past_blockcheck_report=lambda file: {"new.json": report}.get(file),
    )
    bus = _bus(blockcheck=blockcheck)
    assert [row["number"] for row in _outside(bus, "check", "past")["data"]["checks"]] == [1, 2]
    code, text = bus.dispatcher.execute(["check", "past", "sites", "1"])
    assert code == 0 and text.splitlines() == ["Провайдер закрыл Discord", "не открывается  Discord  соединение рвут", "открывается  Яндекс"]
    assert _outside(bus, "check", "past", "sites", "2")["code"] == 1, "its file is gone"


@pytest.mark.parametrize("was_running", (True, False))
def test_the_paired_check_switches_zapret_and_gives_it_back(monkeypatch, was_running) -> None:
    from blockcheck import paired_run
    from cli.commands import check

    monkeypatch.setattr(paired_run, "SETTLE_PAUSE_SECONDS", 0)
    state = {"on": was_running}
    seen: list = []
    runtime = SimpleNamespace(
        is_running=lambda: state["on"], start=lambda: state.update(on=True) or True, stop=lambda: state.update(on=False) or True,
    )
    monkeypatch.setattr(check, "_run_once", lambda _core, _call: seen.append(state["on"]) or check.CommandResult(f"on={state['on']}", {"report": {}}))
    answer = _outside(_bus(runtime=runtime), "check", "run", "--both")
    assert answer["ok"] and seen == [was_running, not was_running] and state["on"] is was_running
    assert answer["data"]["first"]["state"] == ("с обходом" if was_running else "без обхода")

    def _broken(_core, _call):
        raise check.CommandFailed("Проверка остановлена.")

    monkeypatch.setattr(check, "_run_once", _broken)
    assert _outside(_bus(runtime=runtime), "check", "run", "--both")["code"] == 1 and state["on"] is was_running


# ---- the buttons «Остановить»


def test_the_stop_buttons_of_the_checks_give_the_command(monkeypatch) -> None:
    from blockcheck.strategy_scan_run_workflow import request_strategy_scan_stop
    from ui import given_commands

    given: list = []
    bus = _bus()
    real = bus.dispatcher.dispatch
    monkeypatch.setattr(bus.dispatcher.__class__, "dispatch", lambda _self, args, **kw: given.append(tuple(args)) or real(args, **kw))
    monkeypatch.setattr(given_commands, "_given", bus)
    stopped: list = []
    worker = SimpleNamespace(stop=lambda: stopped.append(1))
    request_strategy_scan_stop(worker=worker, schedule_stop_check=lambda _worker: None, stop_worker=lambda item: given_commands.press("check stop", attachment=item))

    from blockcheck.ui.page_run_workflow import request_blockcheck_stop
    from PyQt6.QtWidgets import QLabel, QPushButton

    request_blockcheck_stop(worker=worker, stop_button=QPushButton(), status_label=QLabel(), force_stop=lambda _worker: None, tr_fn=lambda _key, default="": default)
    for module, page_class, method in (("dns.ui.domain_lookup_page", "DomainLookupPage", "stop_lookup"), ("dns.ui.server_check_page", "ServerCheckPage", "stop_check")):
        import importlib

        page = SimpleNamespace(_lane=SimpleNamespace(runtime=SimpleNamespace(worker=worker)), stop_button=QPushButton())
        getattr(getattr(importlib.import_module(module), page_class), method)(page)
        assert not page.stop_button.isEnabled()
    assert given == [("check", "stop"), ("check", "stop"), ("dns", "stop"), ("dns", "stop")] and len(stopped) == 4


def test_a_dns_check_is_stopped_from_another_console() -> None:
    import threading

    began = threading.Event()
    heard: list = []

    def _servers(*, should_stop, on_progress=None):
        began.set()
        for _ in range(500):
            if should_stop():
                heard.append("stop")
                break
            threading.Event().wait(0.01)
        raise ValueError("the rest of the answer is not needed here")

    bus = _bus(dns=SimpleNamespace(run_server_check=_servers))
    check = threading.Thread(target=lambda: _outside(bus, "dns", "servers"))
    check.start()
    assert began.wait(5)
    assert _outside(bus, "dns", "stop")["data"] == {"stopped": 1}
    check.join(5)
    assert heard == ["stop"]
    assert _outside(bus, "dns", "stop")["data"] == {"stopped": 0}


def test_a_command_that_needs_an_object_of_a_page_is_refused_from_outside() -> None:
    from cli.catalog import COMMANDS

    bus = _bus()
    needy = [command for command in COMMANDS if command.window_only]
    assert len(needy) > 30 and all(command.hidden for command in needy)
    for command in needy:
        assert _outside(bus, *command.path)["code"] == 2, command.name


def test_every_edit_of_a_page_can_be_said_in_words() -> None:
    from cli.catalog import help_rows
    from cli.commands.edits import IN_WORDS, PRESET_EDITS, PROFILE_EDITS

    known = {command.name for command in help_rows()}
    for section, edits in (("profile", PROFILE_EDITS), ("preset", PRESET_EDITS)):
        assert set(IN_WORDS[section]) == set(edits)
        assert {word for word in IN_WORDS[section].values() if word} <= known


def test_every_visible_command_is_told_in_the_help_only_once() -> None:
    from cli.catalog import COMMANDS

    assert len({command.path for command in COMMANDS}) == len(COMMANDS)
    assert all(command.summary for command in COMMANDS)
