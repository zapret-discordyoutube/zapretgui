"""Чужой winws рядом с работающим Zapret: уведомление с кнопкой и её действие (winws_runtime.runtime.foreign_winws)."""

from __future__ import annotations

from types import SimpleNamespace

from winws_runtime.runtime import foreign_winws

FOREIGN = {4520: r"c:\users\<user>\desktop\zapret-discord-youtube-1.9.9d\bin\winws.exe"}


def test_notification_names_the_other_build_and_offers_the_button():
    payload = foreign_winws.notification_for(FOREIGN)
    assert "zapret-discord-youtube-1.9.9d" in payload["content"]
    kinds = [b["kind"] for b in payload["buttons"]]
    assert kinds == [foreign_winws.ACTION_CLOSE, "dismiss"]
    assert payload["buttons"][0]["value"] == "4520"
    assert foreign_winws.notification_for({}) is None


def test_failed_start_beside_another_copy_offers_close_and_start():
    # auto reports 2026-12-21: the start failed on «Драйвер WinDivert (Monkey) выгружается, но его ещё держит другая
    # программа» with another zapret's winws running — only a red error, no button
    from app.feature_facades.runtime_parts import RuntimeObjects

    shown = []
    state = {"snapshot": SimpleNamespace(running=False, phase="failed")}
    objects = RuntimeObjects(runtime_service=SimpleNamespace(snapshot=lambda: state["snapshot"]))
    objects.notify = shown.append
    objects.observe_foreign_processes(FOREIGN)
    assert shown[-1]["title"] == "Другой обход мешает запуску"
    assert shown[-1]["buttons"][0]["kind"] == foreign_winws.ACTION_CLOSE_AND_START
    assert shown[-1]["slot"] == foreign_winws.SLOT

    state["snapshot"] = SimpleNamespace(running=True, phase="running")  # started after all: the ordinary warning
    objects.observe_foreign_processes(FOREIGN)
    assert shown[-1]["buttons"][0]["kind"] == foreign_winws.ACTION_CLOSE and len(shown) == 2

    objects2 = RuntimeObjects(runtime_service=SimpleNamespace(snapshot=lambda: SimpleNamespace(running=False, phase="stopped")))
    objects2.notify = shown.append
    objects2.observe_foreign_processes(FOREIGN)  # stopped by the person: another bypass is their choice
    assert len(shown) == 2


def test_copy_that_ran_before_the_failed_start_is_judged_again_when_the_phase_changes():
    # win10 22.0.1.58: the monitor reported the copy while the start was still running, then never again — no button
    from app.feature_facades.runtime import RuntimeFeature
    from app.state_store import MainWindowStateStore

    store = MainWindowStateStore()
    feature = RuntimeFeature(runtime_service=SimpleNamespace(snapshot=lambda: store_snapshot()), ui_state=store)

    def store_snapshot():
        state = store.snapshot()
        return SimpleNamespace(running=state.launch_running, phase=state.launch_phase)

    shown = []
    alive = set(FOREIGN)
    feature.objects.notify = shown.append
    feature.objects.foreign_alive = lambda pids: set(pids) & alive
    store.update(launch_phase="starting", launch_running=False)
    feature.objects.observe_foreign_processes(FOREIGN)
    assert shown == []  # still starting
    store.update(launch_phase="failed")
    assert shown and shown[-1]["buttons"][0]["kind"] == foreign_winws.ACTION_CLOSE_AND_START

    # «Закрыть другую копию и запустить»: the copy is gone before the monitor says so, Zapret starts
    alive.clear()
    store.update(launch_phase="running", launch_running=True)
    assert shown[-1]["dismiss"] is True  # the warning goes away, no «рядом с работающим Zapret» for a closed copy


def test_close_and_start_starts_zapret_again_after_the_copy_is_closed():
    from unittest.mock import Mock

    from PyQt6.QtWidgets import QApplication, QWidget

    from ui.window_notification_center import WindowNotificationCenter

    app = QApplication.instance() or QApplication([])
    parent = QWidget()
    start = Mock()
    actions = SimpleNamespace(close_foreign_winws=Mock(), start_dpi=start)
    center = WindowNotificationCenter(
        parent,
        startup_state=SimpleNamespace(post_init_ready=True, background_init_started=True),
        runtime_actions=actions, create_open_url_worker=Mock(), create_notification_action_worker=Mock(),
        show_tray_notification=Mock(), show_page=Mock(), is_window_visible=lambda: True,
        is_window_minimized=lambda: False,
    )
    notes = []
    center.notify = notes.append
    center._close_bar = lambda bar: None
    center._finish_close_foreign_winws((True, "Закрыто: zapret-discord-youtube-1.9.9d.", []), context={"start_after": True})
    start.assert_called_once_with()
    assert "Zapret запускается" in notes[-1]["content"]
    center._finish_close_foreign_winws((False, "Не удалось закрыть: x.", []), context={"start_after": True})
    start.assert_called_once_with()  # not again after a failed close


def test_close_kills_what_is_foreign_now_not_the_pids_of_an_old_notification():
    # win10 2026-12-21: an old notification (its copy already gone) must still close the copy that runs now
    killed = []
    scan = lambda: SimpleNamespace(foreign_paths={22032: r"c:\temp\zapret-discord-youtube-test\bin\winws.exe"})
    kill = lambda pid, wait_timeout_ms: killed.append(pid) or True
    ok, text, _ = foreign_winws.close(["1360"], scan=scan, kill=kill)
    assert ok and killed == [22032] and "zapret-discord-youtube-test" in text


def test_close_when_already_gone_and_when_kill_fails():
    gone = lambda: SimpleNamespace(foreign_paths={})
    assert foreign_winws.close(["4520"], scan=gone, kill=lambda *a, **k: True)[0] is True
    still = lambda: SimpleNamespace(foreign_paths=dict(FOREIGN))
    ok, text, _ = foreign_winws.close(["4520"], scan=still, kill=lambda *a, **k: False)
    assert not ok and "Закройте её сами" in text


def test_runtime_warns_with_the_button_once_per_set():
    from app.feature_facades.runtime_parts import RuntimeObjects

    shown = []
    objects = RuntimeObjects(runtime_service=SimpleNamespace(snapshot=lambda: SimpleNamespace(running=True)))
    objects.notify = shown.append
    objects.observe_foreign_processes(FOREIGN)
    objects.observe_foreign_processes(FOREIGN)
    assert len(shown) == 1 and shown[0]["buttons"][0]["kind"] == foreign_winws.ACTION_CLOSE


def test_button_routes_to_the_runtime_action():
    from ui.window_notification_actions import WindowNotificationActionHandler, WindowNotificationRuntimeActions

    calls = []
    actions = WindowNotificationRuntimeActions(
        is_available=lambda: True, cancel_start_after_conflict_prompt=lambda *_: None,
        execute_windivert_autofix=lambda *_: (True, ""), install_windows_server_wlanapi=lambda: (True, ""),
        prepare_launch_conflict_resolution=lambda *a, **k: (True, ""),
        continue_start_after_conflict_resolution=lambda *_: None, close_foreign_winws=lambda v: (True, "", []),
    )
    handler = WindowNotificationActionHandler(
        notify=lambda *_: None, runtime_actions=actions, show_page=lambda *a, **k: None, open_url=lambda *_: None,
        request_disable_proxy=lambda *_: None, request_disable_kaspersky_warning=lambda *_: None,
        request_disable_telega_warning=lambda *_: None, request_windivert_autofix=lambda *_: None,
        request_windows_server_wlanapi_install=lambda *_: None, request_launch_conflict_action=lambda *_: None,
        request_close_foreign_winws=lambda value, bar, **kw: calls.append((value, kw.get("start_after"))),
    )
    handler.build_action_callback({"kind": foreign_winws.ACTION_CLOSE, "value": "4520"}, None)()
    handler.build_action_callback({"kind": foreign_winws.ACTION_CLOSE_AND_START, "value": "4520"}, None)()
    assert calls == [("4520", False), ("4520", True)]


def test_one_place_for_the_warning_and_it_goes_away_when_no_copy_is_left():
    # win10 22.0.1.53: warnings piled up (one per new set of processes) and stayed after the copy was closed
    from app.feature_facades.runtime_parts import RuntimeObjects

    shown = []
    objects = RuntimeObjects(runtime_service=SimpleNamespace(snapshot=lambda: SimpleNamespace(running=True)))
    objects.notify = shown.append
    objects.observe_foreign_processes({})
    assert shown == []  # nothing was shown, nothing to take away
    objects.observe_foreign_processes(FOREIGN)
    objects.observe_foreign_processes({4600: r"c:\temp\zapret-discord-youtube-new\bin\winws.exe"})
    objects.observe_foreign_processes({})
    assert [p["slot"] for p in shown] == [foreign_winws.SLOT] * 3
    assert [p["dismiss"] for p in shown] == [False, False, True]


def test_foreign_copy_is_a_warning_in_the_log_not_an_error():
    # auto reports 2026-12-21: logged as an error it was the top report group (split by PID and folder)
    # and the logger echoed it as a second red toast next to the notification with the button
    from unittest.mock import patch

    from app.feature_facades.runtime_parts import RuntimeObjects

    objects = RuntimeObjects(runtime_service=SimpleNamespace(snapshot=lambda: SimpleNamespace(running=True)))
    objects.notify = lambda payload: None
    with patch("log.log.log") as log:
        objects.observe_foreign_processes(FOREIGN)
    levels = [c.args[1] for c in log.call_args_list if "посторонний winws" in c.args[0]]
    assert levels == ["WARNING"]


def test_center_keeps_one_bar_per_slot_and_dismiss_closes_it():
    from unittest.mock import Mock

    from PyQt6.QtWidgets import QApplication, QWidget

    from ui.window_notification_center import WindowNotificationCenter

    app = QApplication.instance() or QApplication([])
    parent = QWidget()
    parent.resize(1000, 700)
    center = WindowNotificationCenter(
        parent,
        startup_state=SimpleNamespace(post_init_ready=True, background_init_started=True),
        runtime_actions=Mock(), create_open_url_worker=Mock(), create_notification_action_worker=Mock(),
        show_tray_notification=Mock(), show_page=Mock(), is_window_visible=lambda: True,
        is_window_minimized=lambda: False,
    )
    closed = []
    center._close_bar = lambda bar: closed.append(bar) if bar is not None else None
    center.notify(foreign_winws.notification_for(FOREIGN))
    first = center._slot_bars[foreign_winws.SLOT]
    center.notify(foreign_winws.notification_for({4600: r"c:\temp\zapret-discord-youtube-new\bin\winws.exe"}))
    second = center._slot_bars[foreign_winws.SLOT]
    assert second is not first and closed == [first]
    center.notify(foreign_winws.dismissal())
    assert closed == [first, second] and foreign_winws.SLOT not in center._slot_bars
    parent.deleteLater()
    app.processEvents()


class _Services:
    def __init__(self, found, fail=False):
        self.found, self.fail, self.quiet = found, fail, []

    def of_processes(self, pids):
        return {pid: self.found[pid] for pid in pids if pid in self.found}

    def stop_autostart(self, name):
        if self.fail:
            raise OSError("отказано в доступе")
        self.quiet.append(name)
        return True


def test_a_copy_that_starts_with_windows_does_not_come_back():
    # reports 2026-12-26: 562 of 7018 people in two days, for more than half of them the closed copy was there again
    scan = lambda: SimpleNamespace(foreign_paths=dict(FOREIGN))
    services = _Services({4520: ("zapret", True)})
    ok, text, _ = foreign_winws.close([4520], scan=scan, kill=lambda *a, **k: services.quiet == ["zapret"], services=services)
    assert ok and services.quiet == ["zapret"] and "«zapret»" in text  # before the process is gone: later the service has no number
    by_hand = _Services({4520: ("zapret", False)})
    assert "служба" not in foreign_winws.close([4520], scan=scan, kill=lambda *a, **k: True, services=by_hand)[1] and by_hand.quiet == []
    refused = _Services({4520: ("zapret", True)}, fail=True)
    assert foreign_winws.close([4520], scan=scan, kill=lambda *a, **k: True, services=refused)[0] is True


def _forced(shown, closer):
    return foreign_winws.ForcedClose(lambda: shown.append, closer=closer, run=lambda work: work())


def test_another_bypass_is_switched_off_without_a_question():
    # owner 2026-12-26: «zapret-discord-youtube нужно выключать принудительно, как и другие обходы, они мешают»
    from app.feature_facades.runtime_parts import RuntimeObjects

    shown, closed = [], []
    objects = RuntimeObjects(runtime_service=SimpleNamespace(snapshot=lambda: SimpleNamespace(running=True, phase="running")))
    objects.notify = shown.append
    objects.close_foreign = _forced(shown, lambda pids: closed.append(pids) or (True, "Закрыто: x.", []))
    objects.observe_foreign_processes(FOREIGN)
    assert closed == [[4520]] and len(shown) == 1
    assert shown[0]["title"] == "Другой обход выключен" and "zapret-discord-youtube-1.9.9d" in shown[0]["content"]


def test_a_copy_somebody_starts_again_and_again_is_left_to_the_person():
    shown, closed = [], []
    forced = _forced(shown, lambda pids: closed.append(pids) or (True, "Закрыто.", []))
    assert [forced({pid: FOREIGN[4520]}, False) for pid in (1, 2, 3, 4)] == [True, True, True, False]
    assert len(closed) == 3


def test_another_bypass_is_closed_before_the_engine_starts(monkeypatch):
    # 22.0.1.128 on win10: a copy with the same filter — 16 s, two failed starts and an error first, only then it was closed
    from winws_runtime.runtime.preset_launch_service import PresetLaunchService

    shown, order = [], []
    forced = foreign_winws.ForcedClose(
        lambda: shown.append, closer=lambda pids: order.append(("close", pids)) or (True, "Закрыто: zapret-discord-youtube-1.9.9d.", []),
        run=lambda work: order.append("in the background"),
    )
    monkeypatch.setattr(foreign_winws, "learn_services", lambda foreign: None)
    scans = [SimpleNamespace(foreign_paths=dict(FOREIGN)), SimpleNamespace(foreign_paths={})]
    monkeypatch.setattr("winws_runtime.runtime.process_probe.scan_winws_processes", lambda: scans.pop(0))
    feature = SimpleNamespace(objects=SimpleNamespace(close_foreign=forced))
    service = PresetLaunchService(
        selected_mode=None, launch_method="orchestra", runtime_feature=feature,
        runtime_api=SimpleNamespace(has_residual_processes=lambda silent=True: False),
    )
    monkeypatch.setattr(service, "_check_installation", lambda: None)
    monkeypatch.setattr(service, "_run_launch_method", lambda: order.append("start") or True)
    assert service.run().success and service.run().success
    assert order == [("close", [4520]), "start", "start"]
    assert shown[0]["title"] == "Другой обход выключен" and shown[0]["content"].count("zapret-discord-youtube-1.9.9d") == 1


def test_nothing_is_told_when_the_copy_left_by_itself():
    shown = []
    assert _forced(shown, lambda pids: (True, foreign_winws.ALREADY_GONE, []))(FOREIGN, False)
    assert shown == []


def test_when_it_cannot_be_closed_the_button_is_offered():
    shown = []
    assert _forced(shown, lambda pids: (False, "Не удалось закрыть: x.", []))(FOREIGN, False)
    assert shown[0]["buttons"][0]["kind"] == foreign_winws.ACTION_CLOSE


def test_zapret_starts_by_itself_when_the_copy_that_held_the_driver_is_gone():
    from app.feature_facades.runtime_parts import RuntimeObjects

    state, started = {"phase": "failed"}, []
    objects = RuntimeObjects(runtime_service=SimpleNamespace(snapshot=lambda: SimpleNamespace(running=False, phase=state["phase"])))
    objects.notify = lambda payload: None
    objects.close_foreign = _forced([], lambda pids: (True, "Закрыто.", []))
    objects.start_again = lambda: started.append(1)
    objects.observe_foreign_processes(FOREIGN)
    assert started == []  # still closing: the monitor says when no copy is left
    objects.observe_foreign_processes({})
    objects.observe_foreign_processes({})
    assert started == [1]
    objects.observe_foreign_processes({4521: FOREIGN[4520]})
    state["phase"] = "stopped"  # the person pressed stop meanwhile
    objects.observe_foreign_processes({})
    assert started == [1]


def test_goodbyedpi_is_another_bypass_too(monkeypatch):
    from winws_runtime.runtime import process_probe

    system = SimpleNamespace(
        has=lambda cap: True,
        processes=SimpleNamespace(list_processes=lambda: [(7, "goodbyedpi.exe"), (8, "chrome.exe")], exe_path=lambda pid: r"C:\gdpi\x86_64\goodbyedpi.exe"),
    )
    monkeypatch.setattr(process_probe, "current_platform", lambda: system)
    monkeypatch.setattr(process_probe, "process_is_leaving", lambda pid: False)
    monkeypatch.setattr(process_probe, "get_expected_winws_paths", dict)
    assert list(process_probe.scan_winws_processes().foreign_paths) == [7] and process_probe.alive_winws_pids([7, 8]) == {7}
    assert "GoodbyeDPI" in foreign_winws.notification_for({7: r"c:\gdpi\x86_64\goodbyedpi.exe"})["content"]


def test_the_name_is_the_build_not_an_inner_folder():
    # reports of 22.0.1.128: the notification said «Закрыто: exe» for Zapret Stable and Zapret KVN
    for path, name in {
        r"c:\zapret\stable\exe\winws2.exe": "Zapret Stable",
        r"c:\program files\zapretkvn 0.9.56\app\zapret\exe\winws2.exe": "zapretkvn 0.9.56",
        r"c:\desktop\netzapret\engines\zapret\exe\winws2.exe": "netzapret",
        r"k:\2.0\exe\winws2.exe": "2.0",
        r"d:\zapret\bin\winws.exe": "zapret",
        r"c:\x\zapret-discord-youtube-1.9.9d\bin\winws.exe": "zapret-discord-youtube-1.9.9d",
    }.items():
        assert foreign_winws._folder(path) == name


def test_a_copy_that_keeps_coming_back_names_its_program():
    from app.feature_facades.runtime_parts import RuntimeObjects

    shown = []
    objects = RuntimeObjects(runtime_service=SimpleNamespace(snapshot=lambda: SimpleNamespace(running=True, phase="running")))
    objects.notify = shown.append
    objects.close_foreign = lambda foreign, blocked: False  # closed three times already
    objects.observe_foreign_processes({7: r"c:\zapret\stable\exe\winws2.exe"})
    assert "Zapret Stable" in shown[-1]["content"] and "саму ту программу" in shown[-1]["content"]


def test_a_copy_that_left_while_it_was_being_closed_is_no_failure():
    # reports of 22.0.1.130-133: five of eight people were told «Не удалось закрыть» about a process that was gone within the second
    scans = [SimpleNamespace(foreign_paths=dict(FOREIGN)), SimpleNamespace(foreign_paths={})]
    assert foreign_winws.close([4520], scan=lambda: scans.pop(0), kill=lambda *a, **k: False)[:2] == (True, foreign_winws.ALREADY_GONE)


def test_an_old_install_of_the_program_is_called_so(monkeypatch):
    for path in (r"c:\programdata\zaprettwo\exe\winws2.exe", r"c:\users\<user>\appdata\roaming\zaprettwodev\exe\winws2.exe"):
        assert foreign_winws._folder(path) == "старая установка Zapret"
    told = []
    monkeypatch.setattr("reports.features._submit", lambda *args, **fields: told.append(fields))
    scan = lambda: SimpleNamespace(foreign_paths={1: r"c:\users\ivan\desktop\ivan petrov\bin\winws.exe", 2: r"c:\x\zapretkvn 0.9.56\app\zapret\exe\winws2.exe"})
    foreign_winws.close([1], scan=scan, kill=lambda *a, **k: True)
    assert told[0]["build"] == "other+zapretkvn"  # the kind only, never the name of a folder
