"""Копия своих знаний перед приёмом чужих и перед сбросом (orchestra.knowledge_copy, владелец 2026-12-26)."""

from __future__ import annotations

import os
import sqlite3
from types import SimpleNamespace

import pytest

from orchestra import knowledge_copy as kc
from orchestra import knowledge_transfer as kt
from orchestra.control import OrchestraService
from orchestra.native_store import OrchestraStore
from test_orchestra_knowledge_transfer import _Server, _store, _teacher

_ALL = ("host_stat", "host_lock", "user_lock", "user_block", "strategy_stat")


def _all(store) -> dict:
    return {table: sorted(map(repr, store.rows(f"SELECT * FROM {table}"))) for table in _ALL}


def _service(store) -> OrchestraService:
    def now(change):
        change()
        return False

    return OrchestraService(SimpleNamespace(store=store, apply_user_change=now, restart_soon=lambda: True))


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    monkeypatch.setattr(kt.time, "sleep", lambda _s: None)


def test_bad_knowledge_from_another_computer_is_undone_completely(tmp_path):
    server = _Server()
    code = kt.send(_teacher(tmp_path), link=(server, "one")).code
    mine = _store(tmp_path, "b")
    mine.set_user_lock("tls", "my.site", "mine")
    mine.add_user_block("tls", "y.com", "nope")
    before = _all(mine)

    service = _service(mine)
    got = kt.receive(code, service._apply, link=(server, "two"))
    assert got.copied and "Вернуть прежние" in got.text and _all(mine) != before
    assert kc.last(mine).why == kc.RECEIVE and kc.last(mine).sites == 1

    service.bring_back_knowledge()
    assert _all(mine) == before
    assert kc.last(mine) is None  # вернуть второй раз нечего
    with pytest.raises(ValueError):
        service.bring_back_knowledge()


def test_a_reset_can_be_undone_too_and_three_copies_are_kept(tmp_path):
    store = _teacher(tmp_path)
    before = _all(store)
    service = _service(store)
    service.clear_learned()
    assert store.counts()[0] == 0
    service.bring_back_knowledge()
    assert _all(store) == before
    for _ in range(5):
        kc.save(store, kc.RESET)
    assert len(kc._copies(store)) == kc.KEEP
    assert not [name for name in os.listdir(kc._folder(store)) if not name.endswith(".sqlite")]


def test_an_empty_store_needs_no_copy_and_nothing_foreign_comes_without_one(tmp_path, monkeypatch):
    server = _Server()
    code = kt.send(_teacher(tmp_path), link=(server, "one")).code
    fresh = _store(tmp_path, "c")
    assert kc.save(fresh, kc.RECEIVE) is False
    fresh.set_user_lock("tls", "my.site", "mine")
    before = _all(fresh)

    def broken(*_args):
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(kc, "save", broken)
    with pytest.raises(kt.TransferError):
        kt.receive(code, _service(fresh)._apply, link=(server, "two"))
    assert _all(fresh) == before


def test_a_copy_of_an_older_database_fits_the_new_one(tmp_path):
    # до 2026-12-19 в host_stat не было столбцов скорости
    path = tmp_path / "old" / "orchestra.sqlite"
    store = OrchestraStore(str(path))
    store.set_user_lock("tls", "a.com", "one")
    assert kc.save(store, kc.RESET)
    store.add_learned([])
    store.clear_learned()
    kc.bring_back(store)
    assert store.rows("SELECT host, id FROM user_lock") == [("a.com", "one")]


def test_the_page_offers_to_bring_the_old_knowledge_back(tmp_path):
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    from orchestra.ui.settings_page import OrchestraSettingsPage

    called = []
    service = SimpleNamespace(bring_back_knowledge=lambda: called.append(1) or True)
    page = OrchestraSettingsPage(orchestra_feature=SimpleNamespace(service=lambda: service))
    page._reload = lambda: None
    page._action_bg.run = lambda fn, done, failed: done(fn())
    assert page.bring_back_btn.isHidden() and page.copy_label.isHidden()
    page._show_copy(kc.KnowledgeCopy(1798300000.0, kc.RECEIVE, 512, "x"))
    assert not page.bring_back_btn.isHidden() and "512" in page.copy_label.text()
    page._confirm = lambda *_a: False
    page.bring_back_btn.click()
    assert called == []
    page._confirm = lambda *_a: True
    page.bring_back_btn.click()
    assert called == [1]
    page.cleanup()
    assert app is not None
