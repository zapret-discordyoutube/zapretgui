"""Значок в трее не задерживает окно загрузкой модулей Telegram Proxy (автоотчёты 2026-12-22: окно стояло 3–8 с)."""

from __future__ import annotations

import os
import sys
import threading
import time
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QCoreApplication
from PyQt6.QtWidgets import QApplication

import app.ui_thread_marshaller as marshaller
from app.feature_facades.telegram_proxy import TelegramProxyFeature


class _Signal:
    def __init__(self) -> None:
        self.connected: list = []

    def connect(self, callback) -> None:
        self.connected.append((callback, threading.current_thread()))


class _Manager:
    def __init__(self) -> None:
        self.status_changed = _Signal()


def _connect(loaded: bool):
    qt = QApplication.instance() or QApplication([])
    manager, asked = _Manager(), []

    class Feature:
        connect_status_changed = TelegramProxyFeature.connect_status_changed

        def get_proxy_manager(self):
            asked.append(threading.current_thread())
            return manager

    marshaller.reset_shared_ui_thread_marshaller()
    marshaller.install_shared_ui_thread_marshaller()
    modules = {name: module for name, module in sys.modules.items() if name != "telegram_proxy.manager"}
    if loaded:
        modules["telegram_proxy.manager"] = object()
    callback = object()
    try:
        with patch.dict(sys.modules, modules, clear=True):
            Feature().connect_status_changed(callback)
            until = time.monotonic() + 5
            while not manager.status_changed.connected and time.monotonic() < until:
                QCoreApplication.processEvents()
                time.sleep(0.01)
    finally:
        marshaller.reset_shared_ui_thread_marshaller()
    assert qt is not None
    [(connected, thread)] = manager.status_changed.connected
    assert connected is callback and thread is threading.current_thread()
    return asked


def test_first_load_goes_to_the_background_and_the_signal_is_connected_in_the_window_thread():
    asked = _connect(loaded=False)
    assert asked[0] is not threading.current_thread()


def test_loaded_modules_are_connected_at_once():
    assert _connect(loaded=True) == [threading.current_thread()]
