"""Why Telegram Proxy did not start or stop is said to the person and written to the main journal (reports of 22.0.1.112-152)."""

from __future__ import annotations

import os
import socket
import threading
import time
from types import SimpleNamespace

import pytest

import telegram_proxy
from telegram_proxy import TelegramProxyRuntime


@pytest.fixture
def busy_port():
    with socket.create_server(("127.0.0.1", 0)) as server:
        yield server.getsockname()[1]


@pytest.mark.parametrize("holder, words", [
    ((4321, "tgws.exe"), "занят программой tgws.exe (PID 4321)"),
    ((os.getpid(), "Zapret.exe"), "ещё держит прежний запуск прокси"),
    ((0, ""), "занят другой программой"),
])
def test_a_busy_port_is_named_with_its_holder(monkeypatch, busy_port, holder, words):
    monkeypatch.setattr(telegram_proxy, "_port_holder", lambda _port: holder)
    runtime = TelegramProxyRuntime(port=busy_port)
    assert runtime.start() is False
    assert f"порт {busy_port}" in runtime.start_error and words in runtime.start_error
    runtime.stop()


def test_a_port_windows_keeps_for_itself_is_said_so_with_a_free_one(monkeypatch):
    """The first reports of 22.0.1.153: asyncio leaves the code of Windows only in the text of the error."""
    monkeypatch.setattr(telegram_proxy, "_port_holder", lambda _port: (0, ""))
    error = PermissionError(13, "error while attempting to bind on address ('127.0.0.1', 1353): [winerror 10013] сделана попытка доступа")
    said = telegram_proxy._start_error_words(error, "127.0.0.1", 1353)
    assert "порт 1353 Windows держит за собой" in said and "Hyper-V" in said
    free = int(said.split("например ")[1].split(":")[0])
    with socket.create_server(("127.0.0.1", free)):
        assert f"например {free}:" not in telegram_proxy._start_error_words(error, "127.0.0.1", 1353)


def test_the_holder_of_a_port_is_found(busy_port):
    assert telegram_proxy._port_holder(busy_port)[0] == os.getpid()


def test_the_manager_says_the_reason_in_the_main_journal(monkeypatch):
    from telegram_proxy import manager as module

    lines: list[tuple[str, str]] = []
    monkeypatch.setattr(module, "log", lambda text, level="INFO": lines.append((level, text)))
    monkeypatch.setattr(module, "TelegramProxyRuntime",
                        lambda **_kwargs: SimpleNamespace(is_running=False, start=lambda: False, start_error="порт 1353 занят"))
    manager = module.TelegramProxyManager()
    assert manager.start_proxy() is False
    assert lines == [("ERROR", "Telegram Proxy не запустился: порт 1353 занят")]

    from cli.commands.telegram import start
    from cli.model import CommandCall, CommandFailed

    proxy = SimpleNamespace(start_now=lambda: False, get_proxy_manager=lambda: manager)
    with pytest.raises(CommandFailed, match="порт 1353 занят"):
        start(SimpleNamespace(telegram_proxy=proxy), CommandCall(from_window=True))


def test_a_stop_that_hangs_names_the_place(monkeypatch):
    lines: list[tuple[str, str]] = []
    monkeypatch.setattr(telegram_proxy, "app_log", lambda text, level="INFO": lines.append((level, text)))
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
    runtime = TelegramProxyRuntime(port=port)
    assert runtime.start()
    loop, go_on = runtime._loop, threading.Event()

    def stuck_in_the_loop():
        go_on.wait(10)

    loop.call_soon_threadsafe(stuck_in_the_loop)
    time.sleep(0.1)
    runtime.stop()
    go_on.set()
    assert [level for level, _ in lines] == ["WARNING"]
    assert "не остановился за 3." in lines[0][1] and "stuck_in_the_loop" in lines[0][1]
