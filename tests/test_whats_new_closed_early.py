"""«Что нового» закрыли раньше, чем пришёл список изменений: фоновый поток не падает (автоотчёты 2026-12-21:
падение потока whats-new-load, «wrapped C/C++ object of type _HistoryBridge has been deleted»)."""

from __future__ import annotations

import os
import threading

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6 import sip
from PyQt6.QtWidgets import QApplication, QWidget

from updater.ui import update_dialog


def test_history_arriving_after_the_window_is_gone_does_not_crash_the_thread():
    app = QApplication.instance() or QApplication([])
    release = threading.Event()
    errors = []
    old_hook = threading.excepthook
    threading.excepthook = lambda args: errors.append(args.exc_value)

    class Feature:
        def load_release_history(self, version):
            release.wait(5)
            return ()

    try:
        parent = QWidget()
        parent.resize(900, 700)
        dialog = update_dialog.open_whats_new_window(parent, updater_feature=Feature(), version="22.0.1.50")
        bridge = dialog.findChild(update_dialog._HistoryBridge)
        assert bridge is not None
        sip.delete(bridge)
        release.set()
        for thread in threading.enumerate():
            if thread.name == "whats-new-load":
                thread.join(5)
        app.processEvents()
    finally:
        threading.excepthook = old_hook
    assert errors == []
