"""Знания встроенного оркестратора winws2: файл SQLite, общий с движком.

Движок (zapret2-fork, nfq2/winnative/orchestra/orch_store.c) создаёт таблицы, пишет туда
то, чему научился, и читает их при старте. Программа читает тот же файл для страниц
(закреплённые сайты, рейтинги) и пишет только решения пользователя: user_lock (сайт
закреплён за стратегией), user_block (стратегия запрещена для сайта). Пишет она их,
пока движок остановлен: запущенный движок не перечитывает базу, поэтому после
изменения его перезапускают (OrchestraRunner.restart).

Схема совпадает с движком; CREATE IF NOT EXISTS здесь нужен, чтобы пользователь мог
закрепить сайт ещё до первого запуска.
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass

SCHEMA = (
    "CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);"
    "CREATE TABLE IF NOT EXISTS strategy(pool TEXT, id TEXT, tier INTEGER, PRIMARY KEY(pool, id));"
    "CREATE TABLE IF NOT EXISTS strategy_stat(pool TEXT, id TEXT, ok REAL, fail REAL, t REAL, PRIMARY KEY(pool, id));"
    "CREATE TABLE IF NOT EXISTS host_stat(pool TEXT, host TEXT, id TEXT, ok REAL, fail REAL, t REAL, PRIMARY KEY(pool, host, id));"
    "CREATE TABLE IF NOT EXISTS host_lock(pool TEXT, host TEXT, id TEXT, t REAL, PRIMARY KEY(pool, host));"
    "CREATE TABLE IF NOT EXISTS user_block(pool TEXT, host TEXT, id TEXT, PRIMARY KEY(pool, host, id));"
    "CREATE TABLE IF NOT EXISTS user_lock(pool TEXT, host TEXT, id TEXT, PRIMARY KEY(pool, host));"
    "CREATE TABLE IF NOT EXISTS run(id INTEGER PRIMARY KEY, started REAL, ended REAL, chooses INTEGER, successes INTEGER,"
    " fails INTEGER, locks INTEGER, unlocks INTEGER, dpi_changes INTEGER);"
    "INSERT OR IGNORE INTO meta VALUES('schema_version', '1');"
)


@dataclass(frozen=True)
class HostLock:
    strategy: str
    user: bool


@dataclass(frozen=True)
class StrategyStat:
    successes: int
    failures: int

    @property
    def rate(self) -> int:
        total = self.successes + self.failures
        return round(100 * self.successes / total) if total else 0


def normalize_host(host: str) -> str:
    return str(host or "").strip().lower().rstrip(".")


class OrchestraStore:
    def __init__(self, path: str):
        self.path = str(path)

    def _connect(self) -> sqlite3.Connection:
        folder = os.path.dirname(self.path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        # the engine holds the file in WAL mode while it runs : readers do not wait for it
        con = sqlite3.connect(self.path, timeout=5)
        con.executescript(SCHEMA)
        return con

    def version(self) -> tuple:
        """Changes when the engine or the program wrote the database: pages skip a reload when it is the same."""
        stamp = []
        for suffix in ("", "-wal"):
            try:
                st = os.stat(self.path + suffix)
                stamp.append((st.st_mtime_ns, st.st_size))
            except OSError:
                stamp.append(None)
        return tuple(stamp)

    def _read(self, sql: str, args: tuple = ()) -> list[tuple]:
        # no schema here : reading must not write into the file of a running engine
        if not os.path.exists(self.path):
            return []
        try:
            with closing(sqlite3.connect(self.path, timeout=5)) as con:
                return list(con.execute(sql, args))
        except sqlite3.OperationalError:
            # a table an older engine did not create yet
            return []

    def rows(self, sql: str, args: tuple = ()) -> list[tuple]:
        """Чтение для соседних модулей (orchestra.knowledge_transfer); нет базы или таблицы — пусто."""
        return self._read(sql, args)

    def add_learned(self, statements: list[tuple[str, tuple]]) -> None:
        """Знания с другого устройства одной транзакцией: либо все, либо ничего. Движок в это время стоит."""
        with closing(self._connect()) as con, con:
            # столбцы скорости появились 2026-12-19; в базе, которую создала программа, их ещё нет (движок добавит те же)
            have = {row[1] for row in con.execute("PRAGMA table_info(host_stat)")}
            for name, kind in (("ms", "REAL"), ("nms", "INTEGER"), ("kbs", "REAL"), ("nkbs", "INTEGER")):
                if name not in have:
                    con.execute(f"ALTER TABLE host_stat ADD COLUMN {name} {kind}")
            for sql, args in statements:
                con.execute(sql, args)

    def _write(self, *statements: tuple[str, tuple]) -> None:
        with closing(self._connect()) as con, con:
            for sql, args in statements:
                con.execute(sql, args)

    # ---- reading -------------------------------------------------------------------------

    def locks(self) -> dict[str, dict[str, HostLock]]:
        """{pool: {host: HostLock}} ; a lock of the user wins over a learned one."""
        result: dict[str, dict[str, HostLock]] = {}
        for pool, host, strategy in self._read("SELECT pool, host, id FROM host_lock"):
            result.setdefault(pool, {})[host] = HostLock(strategy, False)
        for pool, host, strategy in self._read("SELECT pool, host, id FROM user_lock"):
            result.setdefault(pool, {})[host] = HostLock(strategy, True)
        return result

    def user_blocks(self) -> dict[str, dict[str, list[str]]]:
        result: dict[str, dict[str, list[str]]] = {}
        for pool, host, strategy in self._read("SELECT pool, host, id FROM user_block ORDER BY pool, host, id"):
            result.setdefault(pool, {}).setdefault(host, []).append(strategy)
        return result

    # one row per site: its lock (the user's wins) or else its best strategy, with that strategy's counts.
    # SQLite picks the best strategy in C and lets the window run meanwhile; the Python loop over every
    # (site, strategy) row held the interpreter lock for 50-150 ms every 4 s and the big table froze
    # (owner 2026-12-17: «все еще виснет на большой таблице»)
    _SITES_SQL = """
        WITH s AS (
            SELECT pool, host, id, CAST(ROUND(ok) AS INTEGER) AS ok, CAST(ROUND(fail) AS INTEGER) AS fail
            FROM host_stat WHERE ROUND(ok) > 0 OR ROUND(fail) > 0),
        best AS (
            SELECT pool, host, id, ok, fail, ROW_NUMBER() OVER (
                PARTITION BY pool, host
                ORDER BY ROUND(100.0 * ok / (ok + fail)) DESC, ok DESC, id) AS n
            FROM s),
        lk AS (
            SELECT pool, host, id, 1 AS user FROM user_lock
            UNION ALL
            SELECT pool, host, id, 0 FROM host_lock h
            WHERE NOT EXISTS (SELECT 1 FROM user_lock u WHERE u.pool = h.pool AND u.host = h.host)),
        keys AS (SELECT pool, host FROM s UNION SELECT pool, host FROM lk)
        SELECT k.pool, k.host,
               COALESCE(lk.id, best.id, '') AS strategy,
               lk.id IS NOT NULL AS locked,
               COALESCE(lk.user, 0) AS user_locked,
               COALESCE(s.ok, 0), COALESCE(s.fail, 0)
        FROM keys k
        LEFT JOIN lk ON lk.pool = k.pool AND lk.host = k.host
        LEFT JOIN best ON best.pool = k.pool AND best.host = k.host AND best.n = 1
        LEFT JOIN s ON s.pool = k.pool AND s.host = k.host AND s.id = COALESCE(lk.id, best.id)
    """

    def site_rows(self) -> list[tuple]:
        """[(pool, host, strategy, locked, user_locked, successes, failures)] for the sites table."""
        return self._read(self._SITES_SQL)

    def counts(self) -> tuple[int, int, int]:
        """(sites, locked, locked by the user), counted by SQLite."""
        rows = self._read(
            "SELECT"
            " (SELECT COUNT(*) FROM (SELECT pool, host FROM host_stat WHERE ROUND(ok) > 0 OR ROUND(fail) > 0"
            "   UNION SELECT pool, host FROM host_lock UNION SELECT pool, host FROM user_lock)),"
            " (SELECT COUNT(*) FROM (SELECT pool, host FROM host_lock UNION SELECT pool, host FROM user_lock)),"
            " (SELECT COUNT(*) FROM user_lock)"
        )
        return tuple(int(v or 0) for v in rows[0]) if rows else (0, 0, 0)

    def host_stats(self) -> dict[str, dict[str, dict[str, StrategyStat]]]:
        """{pool: {host: {strategy: StrategyStat}}} ; counts the engine saved, rounded."""
        result: dict[str, dict[str, dict[str, StrategyStat]]] = {}
        rows = self._read("SELECT pool, host, id, ok, fail FROM host_stat")
        for pool, host, strategy, ok, fail in rows:
            stat = StrategyStat(int(round(ok or 0)), int(round(fail or 0)))
            if stat.successes or stat.failures:
                result.setdefault(pool, {}).setdefault(host, {})[strategy] = stat
        return result

    def last_runs(self, limit: int = 10) -> list[dict]:
        rows = self._read(
            "SELECT id, started, ended, chooses, successes, fails, locks, unlocks, dpi_changes FROM run ORDER BY id DESC LIMIT ?",
            (int(limit),),
        )
        keys = ("id", "started", "ended", "chooses", "successes", "fails", "locks", "unlocks", "dpi_changes")
        return [dict(zip(keys, row)) for row in rows]

    # ---- decisions of the user (engine stopped) ------------------------------------------

    def set_user_lock(self, pool: str, host: str, strategy: str) -> None:
        host = normalize_host(host)
        self._write(
            ("INSERT OR REPLACE INTO user_lock VALUES(?, ?, ?)", (pool, host, strategy)),
            # a strategy the user wants is not banned for that site any more
            ("DELETE FROM user_block WHERE pool=? AND host=? AND id=?", (pool, host, strategy)),
        )

    def remove_lock(self, pool: str, host: str) -> None:
        host = normalize_host(host)
        self._write(
            ("DELETE FROM user_lock WHERE pool=? AND host=?", (pool, host)),
            ("DELETE FROM host_lock WHERE pool=? AND host=?", (pool, host)),
        )

    def add_user_block(self, pool: str, host: str, strategy: str) -> None:
        host = normalize_host(host)
        self._write(
            ("INSERT OR IGNORE INTO user_block VALUES(?, ?, ?)", (pool, host, strategy)),
            ("DELETE FROM user_lock WHERE pool=? AND host=? AND id=?", (pool, host, strategy)),
            ("DELETE FROM host_lock WHERE pool=? AND host=? AND id=?", (pool, host, strategy)),
        )

    def remove_user_block(self, pool: str, host: str, strategy: str) -> bool:
        host = normalize_host(host)
        if not self._read("SELECT 1 FROM user_block WHERE pool=? AND host=? AND id=?", (pool, host, strategy)):
            return False
        self._write(("DELETE FROM user_block WHERE pool=? AND host=? AND id=?", (pool, host, strategy)))
        return True

    def forget_host(self, pool: str, host: str) -> None:
        """Забыть сайт: всё выученное и закрепления; запреты пользователя остаются.

        Вместе с сайтом забываются его части со своим подбором (s.site.com, движок: orch_part): иначе после «Забыть»
        картинки сайта остались бы на старой стратегии. Закреплённое человеком для части остаётся."""
        host = normalize_host(host)
        part = "%." + host.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        self._write(
            ("DELETE FROM host_stat WHERE pool=? AND host=?", (pool, host)),
            ("DELETE FROM host_lock WHERE pool=? AND host=?", (pool, host)),
            ("DELETE FROM user_lock WHERE pool=? AND host=?", (pool, host)),
            ("DELETE FROM host_stat WHERE pool=? AND host LIKE ? ESCAPE '\\'", (pool, part)),
            ("DELETE FROM host_lock WHERE pool=? AND host LIKE ? ESCAPE '\\'", (pool, part)),
        )

    def drop_user_blocks(self, strategy: str, hosts) -> None:
        """Remove the bans of one strategy for these sites (and their subdomains)."""
        statements = []
        for host in hosts:
            host = normalize_host(host)
            if host:
                statements.append(("DELETE FROM user_block WHERE id=? AND (host=? OR host LIKE ?)", (strategy, host, "%." + host)))
        if statements:
            self._write(*statements)

    def clear_user_blocks(self) -> None:
        self._write(("DELETE FROM user_block", ()))

    def clear_locks(self) -> None:
        self._write(("DELETE FROM user_lock", ()), ("DELETE FROM host_lock", ()))

    def clear_learned(self) -> None:
        """Forget what was learned and every lock; the bans of the user stay."""
        self._write(
            ("DELETE FROM host_stat", ()),
            ("DELETE FROM host_lock", ()),
            ("DELETE FROM user_lock", ()),
            ("DELETE FROM strategy_stat", ()),
        )

    def is_empty(self) -> bool:
        if not os.path.exists(self.path):
            return True
        for table in ("host_stat", "host_lock", "user_lock", "user_block", "strategy_stat"):
            if self._read(f"SELECT 1 FROM {table} LIMIT 1"):
                return False
        return True
