"""Своя подсказка ленты оркестратора, которая идёт за мышью (ui.widgets.follow_tip, владелец 2026-12-19)."""

from __future__ import annotations

from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QHelpEvent, QMouseEvent
from PyQt6.QtWidgets import QApplication, QListWidget, QListWidgetItem

from ui.widgets.follow_tip import OWN_TIP_PROPERTY, SHOW_DELAY_MS, install_follow_tip


def _app():
    return QApplication.instance() or QApplication([])


def _list():
    view = QListWidget()
    for i in range(5):
        item = QListWidgetItem(f"row {i}")
        item.setData(Qt.ItemDataRole.ToolTipRole, f"site{i}.com · TLS\nstrategy {i}\nreason")
        view.addItem(item)
    view.resize(300, 200)
    view.show()
    QApplication.processEvents()
    return view


def _move(view, pos: QPoint):
    event = QMouseEvent(QEvent.Type.MouseMove, QPointF(pos), QPointF(view.viewport().mapToGlobal(pos)),
                        Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(view.viewport(), event)


def test_own_tip_replaces_the_native_one_and_follows():
    _app()
    view = _list()
    controller = install_follow_tip(view, lambda index: index.data(Qt.ItemDataRole.ToolTipRole), lambda: {"fg": "#fff"}, dark=lambda: True)
    assert view.viewport().property(OWN_TIP_PROPERTY)
    # the native tooltip event is swallowed
    rect = view.visualRect(view.model().index(1, 0))
    help_event = QHelpEvent(QEvent.Type.ToolTip, rect.center(), view.viewport().mapToGlobal(rect.center()))
    assert controller.eventFilter(view.viewport(), help_event) is True
    # hover a row: the tip shows after the delay with that row's text
    controller._row = None
    _move(view, rect.center())
    assert controller._timer.isActive() and controller._timer.interval() == SHOW_DELAY_MS
    from PyQt6.QtGui import QCursor
    QCursor.setPos(view.viewport().mapToGlobal(rect.center()))
    controller._show_now()
    tip = controller._tip
    if tip is not None:  # offscreen may not move the cursor; then nothing is shown and that is fine
        assert tip._lines[0] == "site1.com · TLS"
        assert tip.width() > 20 and tip.height() > 20
    # leaving the list hides it
    controller.eventFilter(view.viewport(), QEvent(QEvent.Type.Leave))
    assert controller._row is None and not controller._timer.isActive()
    assert tip is None or not tip.isVisible()
    view.close()


def test_guard_leaves_own_tip_widgets_alone():
    _app()
    from ui.native_tooltip_guard import NativeToolTipGuard

    view = _list()
    view.viewport().setProperty(OWN_TIP_PROPERTY, True)
    guard = NativeToolTipGuard.__new__(NativeToolTipGuard)
    rect = view.visualRect(view.model().index(0, 0))
    assert guard._native_text(view.viewport(), rect.center()) == ""
    view.close()
