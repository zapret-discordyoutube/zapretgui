"""Ошибки из списка автоотчётов 2026-12-25: каждая была у людей, жалоб не было ни одной."""

from __future__ import annotations

import builtins
import os
import threading

import pytest


def test_a_widget_shown_before_it_is_built_does_not_fail_and_says_why(monkeypatch):
    from PyQt6.QtGui import QShowEvent
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    from ui.widgets import half_built
    from ui.widgets.motion_icon import MotionIcon
    from ui.widgets.shimmer_label import ShimmerLabel

    said = []
    monkeypatch.setattr("log.log.log", lambda text, level="INFO": said.append((level, text)))
    monkeypatch.setattr(half_built, "_told", set())
    for widget, field in ((ShimmerLabel("x"), "_pause"), (MotionIcon(), "_twinkle_timer")):
        widget.showEvent(QShowEvent())
        kept = widget.__dict__.pop(field)
        widget.showEvent(QShowEvent())
        widget.__dict__[field] = kept
        widget.close()
    assert [level for level, _t in said] == ["WARNING", "WARNING"]
    assert "ShimmerLabel показан без поля «_pause»: есть только" in said[0][1] and "вызов: " in said[0][1]
    assert app is not None


def test_a_file_the_disk_refuses_does_not_stop_the_bypass(monkeypatch, tmp_path):
    # 22.0.1.97 and .100: the name is made of the content, so one broken file stopped every start for good
    from winws_runtime.runners import zapret2_runner as module

    runner = module.Winws2StrategyRunner.__new__(module.Winws2StrategyRunner) if hasattr(module, "Winws2StrategyRunner") else None
    if runner is None:
        cls = next(value for value in vars(module).values() if isinstance(value, type) and hasattr(value, "_write_winws2_at_config"))
        runner = cls.__new__(cls)
    runner.work_dir = str(tmp_path)
    said, real = [], builtins.open
    monkeypatch.setattr(module, "log", lambda text, level="INFO": said.append((level, text)))
    monkeypatch.setattr(runner, "_build_winws2_at_config_text", lambda text: "--wf-tcp=443\n", raising=False)
    first = runner._write_winws2_at_config("a.txt", "x")

    def refuse(path, mode="r", *args, **kwargs):
        if str(path) == first:
            raise OSError(22, "Invalid argument", str(path))
        return real(path, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", refuse)
    second = runner._write_winws2_at_config("a.txt", "x")
    monkeypatch.undo()
    assert second != first and real(second, encoding="utf-8").read() == "--wf-tcp=443\n"
    assert said[0][0] == "WARNING" and "Invalid argument" in said[0][1]


def test_the_start_does_not_wait_for_a_slow_netsh(monkeypatch):
    from platforms.windows import tcp_timestamps as ts

    release, said = threading.Event(), []
    monkeypatch.setattr(ts, "_done", False)
    monkeypatch.setattr(ts, "WAIT_S", 0.05)
    monkeypatch.setattr(ts, "_netsh", lambda *a, **k: release.wait(5) and "RFC 1323 Timestamps : enabled\n")
    assert ts.ensure_enabled(lambda text, level: said.append((level, text))) is False
    assert said == [("INFO", "Метки времени TCP: netsh отвечает долго, запуск обхода его не ждёт")]
    release.set()
    for thread in threading.enumerate():
        if thread.name == "tcp-timestamps":
            thread.join(2)
    assert ts._done is True


@pytest.mark.skipif(os.name == "nt", reason="подставные вызовы Windows")
@pytest.mark.parametrize("answers, visible, warned", [([0, 0, 0, 0, 1], True, False), ([0] * 200, False, True), ([0, 1], True, False)])
def test_the_tray_icon_waits_for_explorer(monkeypatch, answers, visible, warned):
    from types import SimpleNamespace

    from platforms.windows import tray as module

    cls = next(value for value in vars(module).values() if isinstance(value, type) and hasattr(value, "_retry_add_icon"))
    icon, said, left = cls.__new__(cls), [], list(answers)
    icon._icon_visible, icon._message_window = False, SimpleNamespace(hwnd=1)
    monkeypatch.setattr(module, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(module, "shell32", SimpleNamespace(Shell_NotifyIconW=lambda *_a: left.pop(0) if left else 1), raising=False)
    monkeypatch.setattr(module, "ctypes", SimpleNamespace(byref=lambda value: value), raising=False)
    for name in ("NIM_ADD", "NIM_MODIFY", "NIM_SETVERSION", "NIF_MESSAGE", "NIF_ICON", "NIF_TIP", "NIF_SHOWTIP", "NOTIFYICON_VERSION_4"):
        monkeypatch.setattr(module, name, 0, raising=False)
    monkeypatch.setattr(cls, "_build_notify_icon_data", lambda self, flags: SimpleNamespace(uVersion=0))
    monkeypatch.setattr(module, "log", lambda text, level="INFO": said.append(level))
    pending = []
    monkeypatch.setattr(module, "QTimer", SimpleNamespace(singleShot=lambda _ms, call: pending.append(call)))
    icon._add_icon()
    while pending:
        pending.pop(0)()
    assert icon._icon_visible is visible and ("WARNING" in said) is warned
