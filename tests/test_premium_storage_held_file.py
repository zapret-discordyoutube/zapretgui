"""База Premium открывается заново на каждое действие: файл, занятый на миг другой программой, — не ошибка для человека."""

from __future__ import annotations

import sqlite3

import pytest

from donater import storage
from donater.storage import PremiumStorage


@pytest.fixture
def base(tmp_path, monkeypatch):
    path = tmp_path / "premium.sqlite3"
    monkeypatch.setattr(PremiumStorage, "_path", classmethod(lambda cls: path))
    monkeypatch.setattr(storage.settings_store, "prepare_settings_database", lambda: None)
    monkeypatch.setattr(storage.time, "sleep", lambda _s: None)
    lines: list[str] = []
    monkeypatch.setattr(storage, "log", lambda text, level="INFO": lines.append(f"{level} {text}"))
    PremiumStorage._set_meta("probe", "1")
    return path, lines


def _held(monkeypatch, path, times):
    """Первые times открытий получают файл только для чтения — так SQLite ведёт себя на Windows, когда файл занят."""
    real = sqlite3.connect
    opened: list[sqlite3.Connection] = []

    def connect(target, *args, **kwargs):
        if len(opened) < times:
            conn = real(f"file:{path}?mode=ro", *args, uri=True, **kwargs)
        else:
            conn = real(target, *args, **kwargs)
        opened.append(conn)
        return conn

    monkeypatch.setattr(storage.sqlite3, "connect", connect)
    return opened


def _is_closed(conn) -> bool:
    try:
        conn.execute("SELECT 1")
    except sqlite3.ProgrammingError:
        return True
    return False


def test_a_file_held_for_a_moment_is_opened_again(base, monkeypatch):
    path, lines = base
    opened = _held(monkeypatch, path, times=2)
    PremiumStorage._set_meta("probe", "2")
    assert PremiumStorage._get_meta("probe") == "2"
    assert all(_is_closed(conn) for conn in opened)
    assert any("попытка 1" in line and "readonly" in line for line in lines)
    assert any("открылась с попытки 3" in line for line in lines)
    assert all(line.startswith("INFO") for line in lines)


def test_a_file_held_for_good_is_still_an_error_and_leaves_nothing_open(base, monkeypatch):
    path, _lines = base
    opened = _held(monkeypatch, path, times=99)
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        PremiumStorage._set_meta("probe", "2")
    assert len(opened) == len(storage._REOPEN_PAUSES_S) + 1
    assert all(_is_closed(conn) for conn in opened)


def test_another_trouble_is_not_tried_again(base, monkeypatch):
    calls: list[int] = []

    def broken(cls):
        calls.append(1)
        raise sqlite3.OperationalError("no such table: client_meta")

    monkeypatch.setattr(PremiumStorage, "_open_for_writing", classmethod(broken))
    with pytest.raises(sqlite3.OperationalError):
        PremiumStorage._connect()
    assert len(calls) == 1
