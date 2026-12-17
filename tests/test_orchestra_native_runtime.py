"""Встроенный оркестратор со стороны программы: база, события, списки, перенос, конфиг запуска."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import pytest

from orchestra.native_events import EventTail, format_event
from orchestra.native_lists import NativeBlocks, NativeLocks, learned_data
from orchestra.native_store import OrchestraStore


class FakeRunner:
    def __init__(self, store: OrchestraStore, running: bool = False):
        self.store = store
        self.running = running
        self.pending = []
        self.locked_manager = NativeLocks(self)
        self.blocked_manager = NativeBlocks(self)

    def is_running(self) -> bool:
        return self.running

    def apply_user_change(self, change) -> None:
        if self.running:
            self.pending.append(change)
        else:
            change()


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


def test_event_lines_for_the_log_page():
    import orchestra.page_runtime as runtime

    lock = format_event({"t": 0, "ev": "lock", "pool": "tls", "host": "youtube.com", "strategy": "fake_google", "n": 3})
    assert "🔒 LOCKED: youtube.com [TLS] = strategy fake_google" in lock
    parsed = runtime.parse_log_line_for_strategy(lock)
    assert (parsed.domain, parsed.strategy, parsed.protocol) == ("youtube.com", "fake_google", "tls")
    fail = format_event({"t": 0, "ev": "fail", "pool": "quic", "host": "g.com", "strategy": "q1", "ok": 0, "fail": 2})
    parsed = runtime.parse_log_line_for_strategy(fail)
    assert (parsed.strategy, parsed.protocol) == ("q1", "quic")
    assert runtime.matches_filter(text=fail, domain_filter="", protocol_filter="udp")
    unlock = format_event({"t": 0, "ev": "unlock", "pool": "tls", "host": "a.com", "strategy": "s", "n": 3})
    states = dict(idle_state="i", learning_state="l", running_state="r", unlocked_state="u")
    assert runtime.detect_state_from_line(line=unlock, current_state="r", **states).next_state == "u"
    assert runtime.detect_state_from_line(line=lock, current_state="i", **states).next_state == "r"
    assert format_event({"t": 0, "ev": "choose", "pool": "tls", "host": "a.com", "strategy": "s"}) is None


def test_lists_wait_for_the_engine_to_stop(tmp_path):
    store = OrchestraStore(str(tmp_path / "orchestra.sqlite"))
    runner = FakeRunner(store, running=True)
    runner.locked_manager.lock("ntc.party", "fake2", "tls")
    runner.blocked_manager.block("rutracker.org", "split1", "tls")
    # the page sees the change at once, the database only after the engine stopped
    assert runner.locked_manager.locked_by_askey["tls"]["ntc.party"] == "fake2"
    assert runner.blocked_manager.is_blocked("rutracker.org", "split1")
    assert store.locks() == {} and store.user_blocks() == {}
    for change in runner.pending:
        change()
    assert store.locks()["tls"]["ntc.party"].user
    assert store.user_blocks()["tls"]["rutracker.org"] == ["split1"]


def test_default_pass_block_is_system_and_cannot_be_removed(tmp_path):
    runner = FakeRunner(OrchestraStore(str(tmp_path / "o.sqlite")))
    blocks = runner.blocked_manager
    blocks.load()
    assert blocks.is_default_blocked("cdn.discord.com", "pass")
    assert blocks.is_blocked("youtube.com", "pass")
    assert "pass" in blocks.blocked_by_askey["tls"]["youtube.com"]
    assert not blocks.block("youtube.com", "pass")
    assert not blocks.unblock("youtube.com", "pass")
    assert blocks.block("youtube.com", "fake1") and blocks.unblock("youtube.com", "fake1")


def test_learned_data_for_ratings(tmp_path):
    db = tmp_path / "o.sqlite"
    store = OrchestraStore(str(db))
    _engine_rows(
        db,
        ("INSERT INTO host_lock VALUES('tls', 'a.com', 'fake1', 1)", ()),
        ("INSERT INTO host_lock VALUES('quic', 'b.com', 'q1', 1)", ()),
        ("INSERT INTO host_stat VALUES('tls', 'a.com', 'fake1', 3, 1, 1)", ()),
    )
    data = learned_data(store)
    assert data["tls"] == {"a.com": ["fake1"]} and data["udp"] == {"b.com": ["q1"]}
    assert data["history"]["a.com"]["fake1"]["rate"] == 75

    from orchestra.ratings_workflow import OrchestraRatingsState, build_orchestra_ratings_render_plan

    plan = build_orchestra_ratings_render_plan(
        state=OrchestraRatingsState(no_runner=False, history=data["history"], tls=data["tls"]),
        filter_text="",
        tr_fn=lambda key, default, **kw: default.format(**kw),
    )
    assert "fake1" in plan.history_text and "[TLS LOCK]" in plan.history_text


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
    config = build_native_config(TEMPLATE, catalogs, lambda: None, lua_stub="lua/orchestra.lua")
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
    path = runner._write_runtime_config()
    text = Path(path).read_text(encoding="utf-8")
    orchestra = [line for line in text.splitlines() if line.startswith("--lua-desync=orchestra:")]
    assert len(orchestra) == 1
    data = Path(runner.data_path)
    assert data.name == "orchestra" and data.parent.name == "user"
    for part in ("lock_successes=4", "unlock_fails=2", "events=", "db=", "skip_pass="):
        assert part in orchestra[0]
    assert "youtube.com" in Path(runner.skip_pass_path).read_text(encoding="utf-8")
    assert "--lua-init=@lua/orchestra.lua" in text and "circular" not in text
    assert runner.pool_strategies("tls") == [("google", "Google fake")]
    # the session logs of the orchestrator (start() rotates them first)
    Path(runner.logs_path).mkdir(parents=True, exist_ok=True)
    Path(runner._generate_log_path("20261217_000000")).write_text("x\n", encoding="utf-8")
    assert [entry["id"] for entry in runner.get_log_history()] == ["20261217_000000"]
    assert runner._cleanup_old_logs() == 0
    # the folder the sandboxed engine may write to holds nothing but the orchestrator files
    assert {p.name for p in data.iterdir()} <= {"skip-pass.txt", "orchestra.sqlite", "events.jsonl"}
