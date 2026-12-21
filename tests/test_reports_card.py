"""Карточка «Отчёты разработчикам» на вкладке «Поддержка» страницы журналов (log/ui/reports_card.py)."""

from __future__ import annotations

import os
import threading
import time
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from log.ui import page as logs_page


class FakeLogs(SimpleNamespace):
    def __init__(self):
        super().__init__(get_current_log_file=lambda: "")
        self.enabled_calls: list[bool] = []
        self.sent = []

    def reports_code(self):
        return "ZAP-1234-ABCD-5678"

    def reports_enabled(self):
        return True

    def set_reports_enabled(self, value):
        self.enabled_calls.append(value)

    def send_log_to_developers(self, on_done):
        self.sent.append(on_done)


def _page(logs):
    app = QApplication.instance() or QApplication([])
    page = logs_page.LogsPage(logs_feature=logs, orchestra_feature=SimpleNamespace())
    page.tabs_pivot.setCurrentItem("send")
    page._switch_tab(1)
    app.processEvents()
    return app, page


def test_card_shows_code_switch_and_sends_from_a_thread():
    logs = FakeLogs()
    app, page = _page(logs)
    try:
        widgets = page._reports_widgets
        assert "ZAP-1234-ABCD-5678" in widgets.code_label.text()
        assert widgets.toggle.isChecked()
        widgets.toggle._switch_button.setChecked(False)  # as a click of the person does
        assert logs.enabled_calls == [False]

        widgets.send_btn.click()
        assert not widgets.send_btn.isEnabled() and "Отправляю" in widgets.status_label.text()
        on_done = logs.sent[0]
        worker = threading.Thread(target=on_done, args=("done", "ZAP-1234-ABCD-5678"))
        worker.start()
        worker.join()
        deadline = time.time() + 2
        while time.time() < deadline and not widgets.send_btn.isEnabled():
            app.processEvents()
        assert widgets.send_btn.isEnabled()
        assert widgets.status_label.text() == "Журнал отправлен · ZAP-1234-ABCD-5678"

        widgets.copy_btn.click()
        assert QApplication.clipboard().text() == "ZAP-1234-ABCD-5678"
        assert page.onboarding_target("send")[1] is page.reports_card
    finally:
        page.deleteLater()
