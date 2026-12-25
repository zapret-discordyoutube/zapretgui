"""Блокировка MAX: правила брандмауэра, которые Windows действительно принимает."""

from __future__ import annotations

import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.modules.setdefault("winreg", types.ModuleType("winreg"))

from windows_features import max_blocker  # noqa: E402


def test_every_rule_names_a_full_path(monkeypatch):
    monkeypatch.setattr(max_blocker.os.path, "expandvars", lambda text: text.replace("%LOCALAPPDATA%", r"C:\Users\u\AppData\Local"))
    rules = max_blocker.max_firewall_rules()
    programs = [part.removeprefix("program=") for rule in rules for part in rule if part.startswith("program=")]
    assert len(programs) == len(rules) == 12
    assert all(path[1:3] == ":\\" and "*" not in path and path.endswith(".exe") for path in programs)
    assert {part for rule in rules for part in rule if part.startswith("dir=")} == {"dir=in", "dir=out"}


def test_the_refusal_is_told_with_the_words_of_windows(monkeypatch):
    said = []
    monkeypatch.setattr(max_blocker, "log", lambda text, level="INFO": said.append((text, level)))
    answer = types.SimpleNamespace(returncode=1, stderr="", stdout="\r\nНедопустимый путь.\r\n")
    monkeypatch.setattr(max_blocker.subprocess, "run", lambda *a, **k: answer)
    blocker = max_blocker.MaxBlockerManager.__new__(max_blocker.MaxBlockerManager)
    assert blocker.block_max_in_firewall() is False
    assert "Недопустимый путь." in said[0][0] and "добавлены" not in " ".join(text for text, _level in said)


def test_the_policy_message_is_sent_without_waiting_for_gpupdate(monkeypatch):
    started, sent = [], []
    monkeypatch.setattr(max_blocker.subprocess, "Popen", lambda command, **k: started.append(command))
    monkeypatch.setattr(max_blocker.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("ждать нельзя")))
    monkeypatch.setattr(max_blocker.ctypes, "windll", types.SimpleNamespace(
        user32=types.SimpleNamespace(SendMessageTimeoutW=lambda *a: sent.append(a[1]) or 1)), raising=False)
    max_blocker.MaxBlockerManager.__new__(max_blocker.MaxBlockerManager)._refresh_explorer_policies()
    assert started == [["gpupdate", "/force"]] and sent == [0x001A]
