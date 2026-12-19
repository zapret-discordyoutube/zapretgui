"""Таймеры экрана по тому, что человек видит (ui.ui_activity, владелец 2026-12-19)."""

from __future__ import annotations

from PyQt6.QtWidgets import QApplication

from ui.ui_activity import ACTIVE, AWAY, BACKGROUND, LiveTimer, UiActivity, _decide, ui_activity


def _app():
    return QApplication.instance() or QApplication([])


def test_decide_states():
    assert _decide(shown=None, app_active=False) == ACTIVE  # not known yet: nothing is slowed down
    assert _decide(shown=False, app_active=True) == AWAY
    assert _decide(shown=True, app_active=True) == ACTIVE
    assert _decide(shown=True, app_active=False) == BACKGROUND


def _force(activity: UiActivity, state: str) -> None:
    activity._state = state
    activity.changed.emit(state)


def test_live_timer_follows_the_window():
    _app()
    activity = ui_activity()
    data = LiveTimer(background_ms=10_000)
    frames = LiveTimer(catch_up=False)
    fired = []
    data.timeout.connect(lambda: fired.append(1))
    _force(activity, ACTIVE)
    data.start(1000)
    frames.start(16)
    assert data.running_ms() == 1000 and frames.running_ms() == 16
    _force(activity, BACKGROUND)  # behind other windows: data rarely, frames stop
    assert data.running_ms() == 10_000 and frames.running_ms() is None
    assert data.isActive() and frames.isActive()  # still wanted by their owners
    _force(activity, AWAY)  # minimized: everything stops
    assert data.running_ms() is None and frames.running_ms() is None
    _force(activity, ACTIVE)  # back: full rate and one tick at once for the data
    assert data.running_ms() == 1000 and frames.running_ms() == 16
    QApplication.processEvents()
    assert fired == [1]
    data.stop()
    assert not data.isActive() and data.running_ms() is None
    _force(activity, BACKGROUND)
    assert data.running_ms() is None  # stopped by its owner stays stopped


def test_frame_clock_pauses_when_the_window_is_not_active():
    _app()
    from ui.frame_clock import frame_clock

    activity = UiActivity(None)
    activity._shown = True
    activity._state = ACTIVE
    activity._shown = False
    activity.refresh()  # minimized
    assert activity.state() == AWAY and frame_clock().is_paused()
    frame_clock().set_paused("window-not-active", False)
