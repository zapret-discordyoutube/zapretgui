"""Reveal.eventFilter: an event that comes while the Python side of the filter is half taken apart must not
crash the program («'Reveal' object has no attribute '_widget'» at the end of a BlockCheck run, Stable 2026-12-19)."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent
from PyQt6.QtWidgets import QApplication, QWidget

from ui.widgets.reveal import Reveal


def test_an_event_without_the_widget_attribute_is_ignored():
    app = QApplication.instance() or QApplication([])
    widget = QWidget()
    reveal = Reveal(widget)
    del reveal._widget
    assert reveal.eventFilter(widget, QEvent(QEvent.Type.Show)) is False
    widget.deleteLater()
    assert app is not None
