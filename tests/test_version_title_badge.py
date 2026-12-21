"""Версия в верхней панели — отдельной кликабельной плашкой (владелец 2026-12-21, как в Zapret KVN)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from PyQt6.QtWidgets import QApplication, QHBoxLayout, QLabel, QWidget

from ui.version_title_badge import VersionTitleBadge, title_without_version


class _Window(QWidget):
    def __init__(self):
        super().__init__()
        self.titleBar = QWidget(self)
        self.titleBar.hBoxLayout = QHBoxLayout(self.titleBar)
        self.titleBar.titleLabel = QLabel(self.titleBar)
        self.titleBar.hBoxLayout.addWidget(self.titleBar.titleLabel)
        self.windowTitleChanged.connect(self.titleBar.titleLabel.setText)  # as the frameless title bar does
        self.setWindowTitle("Zapret2 v22.0.1.66")


def test_title_without_version():
    assert title_without_version("Zapret2 v22.0.1.66") == "Zapret2"
    assert title_without_version("Zapret2") == "Zapret2"


def test_version_is_its_own_clickable_badge_that_opens_updates_and_checks():
    from ui import window_state_binder as binder

    app = QApplication.instance() or QApplication([])
    window = _Window()
    badge = binder.bind_version_title_badge(window, "22.0.1.66")
    assert isinstance(badge, VersionTitleBadge) and badge.text() == "v22.0.1.66"
    assert window.titleBar.titleLabel.text() == "Zapret2"  # the name stays, the version moved to the badge
    window.setWindowTitle("Zapret2 v22.0.1.67")
    assert window.titleBar.titleLabel.text() == "Zapret2"
    layout = window.titleBar.hBoxLayout
    assert layout.indexOf(badge) > layout.indexOf(window.titleBar.titleLabel)

    checks = []
    page = SimpleNamespace(check_now=lambda: checks.append(1))
    with patch.object(binder, "show_page") as show, patch("ui.window_adapter.get_loaded_page", return_value=page):
        badge.click()
    show.assert_called_once_with(window, binder.PageName.SERVERS)
    assert checks == [1]
