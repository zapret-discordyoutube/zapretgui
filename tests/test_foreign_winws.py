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


def test_close_kills_what_is_foreign_now_not_the_pids_of_an_old_notification():
    # win10 2026-12-21: an old notification (its copy already gone) must still close the copy that runs now
    killed = []
    scan = lambda: SimpleNamespace(foreign_paths={22032: r"c:	empzapret-discord-youtube-testinwinws.exe"})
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
        request_close_foreign_winws=lambda value, bar: calls.append(value),
    )
    callback = handler.build_action_callback({"kind": foreign_winws.ACTION_CLOSE, "value": "4520"}, None)
    callback()
    assert calls == ["4520"]
