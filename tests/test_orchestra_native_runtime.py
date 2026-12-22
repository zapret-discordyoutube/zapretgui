"""Встроенный оркестратор со стороны программы: база, события, списки, перенос, конфиг запуска."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import pytest

from orchestra.native_events import EventTail, format_event
from orchestra.native_store import OrchestraStore


def _engine_rows(path: Path, *statements) -> None:
    store = OrchestraStore(str(path))
    store._write(*statements)


def test_store_merges_learned_and_user_locks_and_keeps_bans_on_reset(tmp_path):
    db = tmp_path / "orchestra" / "orchestra.sqlite"
    store = OrchestraStore(str(db))
    assert store.locks() == {} and store.is_empty()
    _engine_rows(
        db,
        ("INSERT INTO host_lock VALUES('tls', 'a.com', 'fake1', 1)", ()),
        ("INSERT INTO host_lock VALUES('tls', 'b.com', 'fake1', 1)", ()),
        ("INSERT INTO host_stat VALUES('tls', 'a.com', 'fake1', 3.4, 0.6, 1)", ()),
    )
    store.set_user_lock("tls", "B.com.", "split2")
    store.add_user_block("tls", "c.com", "pass")
    locks = store.locks()["tls"]
    assert (locks["a.com"].strategy, locks["a.com"].user) == ("fake1", False)
    # the user lock wins over the learned one
    assert (locks["b.com"].strategy, locks["b.com"].user) == ("split2", True)
    assert store.user_blocks() == {"tls": {"c.com": ["pass"]}}
    stat = store.host_stats()["tls"]["a.com"]["fake1"]
    assert (stat.successes, stat.failures, stat.rate) == (3, 1, 75)
    # banning the locked strategy drops that lock
    store.add_user_block("tls", "a.com", "fake1")
    assert "a.com" not in store.locks()["tls"]
    store.clear_learned()
    assert store.locks() == {} and store.host_stats() == {}
    assert store.user_blocks()["tls"]["a.com"] == ["fake1"]
    assert store.remove_user_block("tls", "a.com", "fake1") and not store.remove_user_block("tls", "a.com", "fake1")


def test_reading_never_writes_into_the_file_of_a_running_engine(tmp_path):
    db = tmp_path / "orchestra.sqlite"
    # an engine of an older build : no user_lock table yet
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE host_lock(pool TEXT, host TEXT, id TEXT, t REAL, PRIMARY KEY(pool, host))")
    con.execute("INSERT INTO host_lock VALUES('tls', 'a.com', 'x', 1)")
    con.commit()
    con.close()
    before = db.stat().st_mtime_ns
    assert OrchestraStore(str(db)).locks() == {"tls": {"a.com": OrchestraStore(str(db)).locks()["tls"]["a.com"]}}
    assert db.stat().st_mtime_ns == before
    assert not (tmp_path / "orchestra.sqlite-wal").exists()


def test_forgetting_a_site_forgets_its_parts(tmp_path):
    db = tmp_path / "orchestra.sqlite"
    store = OrchestraStore(str(db))
    hosts = ("game.com", "s.game.com", "a.b.game.com", "mygame.com", "game.com.ru", "s.game_com")
    for host in hosts:
        _engine_rows(db, (f"INSERT INTO host_lock VALUES('tls', '{host}', 'x', 1)", ()),
                     (f"INSERT INTO host_stat(pool, host, id, ok, fail, t) VALUES('tls', '{host}', 'x', 3, 0, 1)", ()))
    store.set_user_lock("tls", "pin.game.com", "y")
    store.forget_host("tls", "Game.com")
    assert set(store.locks()["tls"]) == {"mygame.com", "game.com.ru", "s.game_com", "pin.game.com"}
    assert set(store.host_stats()["tls"]) == {"mygame.com", "game.com.ru", "s.game_com"}
    store.forget_host("tls", "game_com")  # «_» is a letter here, not a wildcard
    assert "s.game_com" not in store.locks()["tls"] and "mygame.com" in store.locks()["tls"]


def test_event_tail_reads_only_new_whole_lines(tmp_path):
    path = tmp_path / "events.jsonl"
    tail = EventTail(str(path))
    assert tail.read() == []
    line = {"t": 1797504970, "ev": "lock", "pool": "tls", "host": "youtube.com", "strategy": "fake_google", "ok": 3, "fail": 0, "n": 3}
    path.write_bytes((json.dumps(line) + "\n" + '{"t":1,"ev":"succ').encode())
    assert [e["host"] for e in tail.read()] == ["youtube.com"]
    with open(path, "ab") as f:
        f.write(b'ess","pool":"quic","host":"g.com","strategy":"q1","ok":1,"fail":0,"n":0}\nnot json\n')
    events = tail.read()
    assert [(e["ev"], e["host"]) for e in events] == [("success", "g.com")]
    # the engine started the file over
    path.write_bytes(b"")
    assert tail.read() == []


TEMPLATE = """--wf-tcp-out=443
--lua-init=@lua/zapret-lib.lua
--blob=tls_google:@bin/tls_clienthello_www_google_com.bin
--lua-desync=circular_quality:key=tls:nld=3
--lua-desync=fake:blob=tls_google:strategy=1
--lua-desync=multisplit:pos=2:strategy=2
--lua-desync=old_one:strategy=3
"""


@dataclass(frozen=True)
class Entry:
    strategy_id: str
    args: str
    label: str = ""
    is_composite: bool = False
    name: str = ""


def test_old_numbers_map_to_catalog_ids_through_the_same_desyncs():
    from orchestra.native_migration import number_to_id_map, old_numbers
    from orchestra.native_pool import build_native_config

    assert old_numbers(TEMPLATE)["tls"][2] == ("multisplit:pos=2",)
    catalogs = {"tcp": {
        "google": Entry("google", "--lua-desync=fake:blob=tls_google", "recommended"),
        "split2": Entry("split2", "--lua-desync=multisplit:pos=2"),
    }}
    config = build_native_config(TEMPLATE, catalogs, lambda: None)
    assert number_to_id_map(TEMPLATE, config.pools)["tls"] == {1: "google", 2: "split2"}


def test_runner_reads_the_catalogs_and_fakes_next_to_the_program(tmp_path):
    import orchestra.orchestra_runner as module

    runner = module.OrchestraRunner(zapret_path=str(tmp_path))
    catalogs = Path(runner.paths.strategy_catalogs_dir) / "winws2"
    catalogs.mkdir(parents=True)
    (catalogs / "tcp.txt").write_text("[split2]\nname = Split 2\nlabel = recommended\n--lua-desync=multisplit:pos=2\n", encoding="utf-8")
    loaded = runner._load_catalogs()
    assert list(loaded["tcp"]) == ["split2"]
    assert Path(runner.paths.fakes_catalog_database).parent == Path(runner.paths.strategy_catalogs_dir).parent


def test_runner_writes_a_config_with_its_own_data_folder(tmp_path, monkeypatch):
    import orchestra.orchestra_runner as module

    runner = module.OrchestraRunner(zapret_path=str(tmp_path))
    (tmp_path / "lua").mkdir()
    Path(runner.config_path).write_text(TEMPLATE, encoding="utf-8")
    monkeypatch.setattr(runner, "_load_catalogs", lambda: {"tcp": {"google": Entry("google", "--lua-desync=fake:blob=tls_google", "recommended", name="Google fake")}})
    monkeypatch.setattr(runner, "_load_fakes", lambda: None)
    monkeypatch.setattr(module, "get_orchestra_lock_successes", lambda: 4)
    monkeypatch.setattr(module, "get_orchestra_unlock_fails", lambda: 2)
    runner.current_log_id = "20261217_000000"
    # the sites of known blocked services come from the program's lists (pass is tried last there)
    lists = Path(runner.paths.lists_dir)
    lists.mkdir(parents=True, exist_ok=True)
    (lists / "youtube.txt").write_text("# comment\nyoutube.com\nwww.youtube.com\n", encoding="utf-8")
    # the networks of Russian services shipped with the program: a new site there tries «no bypass» first
    (Path(runner.paths.shipped_lists_dir) / "ipset-ru-white.txt").write_text("77.88.0.0/18\n", encoding="utf-8")
    path = runner._write_runtime_config()
    text = Path(path).read_text(encoding="utf-8")
    orchestra = [line for line in text.splitlines() if line.startswith("--lua-desync=orchestra:")]
    assert len(orchestra) == 1
    data = Path(runner.data_path)
    assert data.name == "orchestra" and data.parent.name == "user"
    for part in ("lock_successes=4", "unlock_fails=2", "events=", "db=", "skip_pass=", "home_ipset="):
        assert part in orchestra[0]
    assert "youtube.com" in Path(runner.skip_pass_path).read_text(encoding="utf-8")
    assert "--lua-init=orchestra=function()end" in text and "circular" not in text
    assert runner.pool_strategies("tls") == [("google", "Google fake")]
    # the session logs of the orchestrator (start() rotates them first)
    Path(runner.logs_path).mkdir(parents=True, exist_ok=True)
    Path(runner._generate_log_path("20261217_000000")).write_text("x\n", encoding="utf-8")
    assert [entry["id"] for entry in runner.get_log_history()] == ["20261217_000000"]
    assert runner._cleanup_old_logs() == 0
    # the folder the sandboxed engine may write to holds nothing but the orchestrator files
    assert {p.name for p in data.iterdir()} <= {"skip-pass.txt", "orchestra.sqlite", "events.jsonl"}
