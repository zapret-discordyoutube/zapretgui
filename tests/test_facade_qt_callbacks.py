"""Методы фасадов уходят в QTimer.singleShot: Qt берёт слабую ссылку на объект, а класс со slots её не даёт сам.

22.0.1.87: второй выбор прозрачности подряд, второе нажатие Telegram-прокси в трее и вторая правка его настроек, пока
первая ещё выполняется, показывали ошибку («cannot create weak reference»), хотя само действие Qt всё же выполнял."""

from __future__ import annotations

import ast
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QCoreApplication

FACADES = Path(__file__).resolve().parents[1] / "src" / "app" / "feature_facades"


def _own_methods_given_to_a_timer(node: ast.ClassDef) -> list[str]:
    methods = {item.name for item in node.body if isinstance(item, ast.FunctionDef)}
    found = []
    for call in ast.walk(node):
        if not isinstance(call, ast.Call) or "singleShot" not in ast.unparse(call):
            continue
        for value in [*call.args, *(k.value for k in call.keywords)]:
            if isinstance(value, ast.Attribute) and ast.unparse(value.value) == "self" and value.attr in methods:
                found.append(value.attr)
    return found


def test_slotted_facades_that_use_timers_allow_weak_references():
    checked, broken = 0, []
    for path in sorted(FACADES.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.ClassDef) or not _own_methods_given_to_a_timer(node):
                continue
            checked += 1
            header = " ".join(ast.unparse(d) for d in node.decorator_list)
            if "slots=True" in header and "weakref_slot=True" not in header:
                broken.append(f"{path.name}: {node.name}")
    assert checked >= 2 and broken == []


def test_the_last_of_several_quick_opacity_choices_is_saved(monkeypatch):
    import settings.appearance as appearance
    from app.feature_facades.appearance import AppearanceFeature
    from app.feature_facades.tray import TrayFeature

    app = QCoreApplication.instance() or QCoreApplication([])
    saved, errors = [], []
    monkeypatch.setattr(sys, "excepthook", lambda kind, error, trace: errors.append(repr(error)))
    monkeypatch.setattr(appearance, "save_window_opacity", lambda value: time.sleep(0.05) or saved.append(value))
    feature = TrayFeature(_deps=SimpleNamespace(set_window_opacity=lambda *a: None), _runtime_feature=None, _telegram_proxy_feature=None)
    feature.configure(create_opacity_save_worker=lambda value: AppearanceFeature().create_appearance_save_worker(0, action="window_opacity", value=value))
    for value in (70, 64, 55):
        feature.apply_window_opacity(value)
    until = time.monotonic() + 5
    while time.monotonic() < until and saved[-1:] != [55]:
        app.processEvents()
        time.sleep(0.005)
    assert saved == [70, 55] and errors == []
