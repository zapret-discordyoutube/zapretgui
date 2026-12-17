"""Оркестратор для страниц программы: одно место, через которое интерфейс видит и меняет оркестратор.

Без Qt: страницы зовут эти функции в фоне (orchestra.ui.background) и рисуют результат.
Всё, что знает оркестратор, лежит в его базе (orchestra.native_store); работающий движок
сообщает о новом событиями (OrchestraRunner.output_callback / event_callback).
Решения пользователя (закрепить, запретить, забыть сайт) пишутся в базу, пока движок
остановлен: при работающем движке он перезапускается (его память сохраняется при выходе).
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field

from orchestra.defaults import ASKEY_ALL, PASS_STRATEGY, is_default_blocked_pass_domain
from orchestra.native_store import normalize_host

# Протоколы в порядке показа и их подписи
POOL_TITLES = {
    "tls": "TLS",
    "http": "HTTP",
    "quic": "QUIC",
    "discord": "Discord",
    "wireguard": "WireGuard",
    "mtproto": "MTProto",
    "dns": "DNS",
    "stun": "STUN",
    "unknown": "UDP (прочее)",
    "tcp_other": "TCP (прочее)",
}


@dataclass(frozen=True)
class SiteRow:
    host: str
    pool: str
    strategy: str          # закреплённая, иначе лучшая по успехам; пусто — ещё не пробовали
    locked: bool
    user_locked: bool
    successes: int
    failures: int
    banned: tuple[str, ...] = ()

    @property
    def rate(self) -> int:
        total = self.successes + self.failures
        return round(100 * self.successes / total) if total else 0


@dataclass(frozen=True)
class Overview:
    running: bool
    sites: int
    locked: int
    user_locked: int
    session_successes: int = 0
    session_failures: int = 0
    session_locks: int = 0
    last_error: str = ""


@dataclass
class Settings:
    lock_successes: int
    unlock_fails: int
    debug_log: bool
    whitelist_user: list[str] = field(default_factory=list)
    whitelist_system: list[str] = field(default_factory=list)
    programs_mode: str = "off"
    programs: list[str] = field(default_factory=list)


class OrchestraService:
    def __init__(self, runner):
        self.runner = runner
        self._lock = threading.Lock()

    # ---- чтение -------------------------------------------------------------------------

    def version(self) -> tuple:
        store = getattr(self.runner, "store", None)
        return store.version() if store is not None and hasattr(store, "version") else (time.time(),)

    def overview(self) -> Overview:
        runner = self.runner
        locks = runner.store.locks()
        sites = {(pool, host) for pool, hosts in runner.store.host_stats().items() for host in hosts}
        sites |= {(pool, host) for pool, hosts in locks.items() for host in hosts}
        counts = dict(getattr(runner, "session_counts", {}) or {})
        return Overview(
            running=bool(runner.is_running()),
            sites=len(sites),
            locked=sum(len(hosts) for hosts in locks.values()),
            user_locked=sum(1 for hosts in locks.values() for info in hosts.values() if info.user),
            session_successes=int(counts.get("success", 0)),
            session_failures=int(counts.get("fail", 0)),
            session_locks=int(counts.get("lock", 0)),
            last_error=str(getattr(runner, "last_start_error", "") or ""),
        )

    def sites(self) -> list[SiteRow]:
        store = self.runner.store
        stats = store.host_stats()
        locks = store.locks()
        blocks = store.user_blocks()
        keys = {(pool, host) for pool, hosts in stats.items() for host in hosts}
        keys |= {(pool, host) for pool, hosts in locks.items() for host in hosts}
        rows: list[SiteRow] = []
        for pool, host in keys:
            per_strategy = stats.get(pool, {}).get(host, {})
            lock = locks.get(pool, {}).get(host)
            if lock is not None:
                strategy = lock.strategy
            elif per_strategy:
                strategy = max(per_strategy.items(), key=lambda item: (item[1].rate, item[1].successes))[0]
            else:
                strategy = ""
            stat = per_strategy.get(strategy)
            rows.append(SiteRow(
                host=host,
                pool=pool,
                strategy=strategy,
                locked=lock is not None,
                user_locked=bool(lock and lock.user),
                successes=stat.successes if stat else 0,
                failures=stat.failures if stat else 0,
                banned=tuple(blocks.get(pool, {}).get(host, [])),
            ))
        rows.sort(key=lambda row: (not row.locked, row.host, row.pool))
        return rows

    def strategy_stats(self, host: str, pool: str) -> list[tuple[str, int, int]]:
        """Все стратегии, которые пробовали для сайта: (id, успехи, неудачи), лучшие сверху."""
        per = self.runner.store.host_stats().get(pool, {}).get(normalize_host(host), {})
        return sorted(((sid, st.successes, st.failures) for sid, st in per.items()), key=lambda x: (-(x[1] / max(1, x[1] + x[2])), -x[1]))

    def pool_strategies(self, pool: str) -> list[tuple[str, str]]:
        return list(self.runner.pool_strategies(pool))

    def settings(self) -> Settings:
        from orchestra.orchestra_runner import DEFAULT_WHITELIST_DOMAINS
        from settings.store import (
            get_orchestra_keep_debug_file,
            get_orchestra_lock_successes,
            get_orchestra_settings,
            get_orchestra_unlock_fails,
            get_orchestra_whitelist_user_domains,
        )

        values = get_orchestra_settings() or {}

        return Settings(
            lock_successes=int(get_orchestra_lock_successes()),
            unlock_fails=int(get_orchestra_unlock_fails()),
            debug_log=bool(get_orchestra_keep_debug_file()),
            whitelist_user=sorted(get_orchestra_whitelist_user_domains()),
            whitelist_system=sorted(DEFAULT_WHITELIST_DOMAINS),
            programs_mode=str(values.get("programs_mode") or "off"),
            programs=list(values.get("programs") or []),
        )

    def bans(self) -> list[tuple[str, str, str, bool]]:
        """(сайт, протокол, стратегия, системный) — запреты пользователя и системные pass."""
        rows = [(host, pool, sid, False) for pool, hosts in self.runner.store.user_blocks().items() for host, ids in hosts.items() for sid in ids]
        from orchestra.defaults import DEFAULT_BLOCKED_PASS_DOMAINS

        rows += [(host, "tls", PASS_STRATEGY, True) for host in sorted(DEFAULT_BLOCKED_PASS_DOMAINS)]
        return sorted(rows, key=lambda row: (row[3], row[0], row[1], row[2]))

    def logs(self) -> list[dict]:
        return list(self.runner.get_log_history())

    def log_text(self, log_id: str) -> str:
        return self.runner.get_log_content(log_id) or ""

    # ---- изменения ----------------------------------------------------------------------

    def _apply(self, change) -> bool:
        """Изменение базы: сразу без движка, иначе остановить, записать, запустить."""
        runner = self.runner
        with self._lock:
            if not runner.is_running():
                change(runner.store)
                return False
            runner.apply_user_change(lambda: change(runner.store))
            runner.restart()
            return True

    def pin(self, host: str, pool: str, strategy: str) -> bool:
        host = normalize_host(host)
        if not host or not strategy or pool not in ASKEY_ALL:
            raise ValueError("нужны сайт, протокол и стратегия")
        return self._apply(lambda store: store.set_user_lock(pool, host, strategy))

    def unpin(self, host: str, pool: str) -> bool:
        host = normalize_host(host)
        return self._apply(lambda store: store.remove_lock(pool, host))

    def ban(self, host: str, pool: str, strategy: str) -> bool:
        host = normalize_host(host)
        if strategy == PASS_STRATEGY and is_default_blocked_pass_domain(host):
            return False
        return self._apply(lambda store: store.add_user_block(pool, host, strategy))

    def unban(self, host: str, pool: str, strategy: str) -> bool:
        host = normalize_host(host)
        return self._apply(lambda store: store.remove_user_block(pool, host, strategy))

    def forget(self, host: str, pool: str) -> bool:
        host = normalize_host(host)
        return self._apply(lambda store: store.forget_host(pool, host))

    def clear_learned(self) -> bool:
        return self._apply(lambda store: store.clear_learned())

    def clear_bans(self) -> bool:
        return self._apply(lambda store: store.clear_user_blocks())

    def set_rules(self, lock_successes: int, unlock_fails: int) -> bool:
        from settings.store import set_orchestra_lock_successes, set_orchestra_unlock_fails

        set_orchestra_lock_successes(max(1, min(10, int(lock_successes))))
        set_orchestra_unlock_fails(max(1, min(10, int(unlock_fails))))
        # the engine reads them at start
        if self.runner.is_running():
            self.runner.restart()
            return True
        return False

    def set_programs(self, mode: str, programs) -> bool:
        """Which programs the orchestrator handles: off / only / skip and the exe names; applied at the next start."""
        from profile.program_lists import normalize_programs
        from settings.store import set_orchestra_settings

        names = list(normalize_programs(programs))
        mode = mode if mode in ("only", "skip") and names else "off"
        set_orchestra_settings({"programs_mode": mode, "programs": names})
        if self.runner.is_running():
            self.runner.restart()
            return True
        return False

    def set_debug_log(self, enabled: bool) -> None:
        from settings.store import set_orchestra_keep_debug_file

        set_orchestra_keep_debug_file(bool(enabled))
        self.runner.set_keep_debug_file(bool(enabled))

    def whitelist_add(self, domain: str) -> bool:
        return bool(self.runner.add_to_whitelist(domain))

    def whitelist_remove(self, domain: str) -> bool:
        return bool(self.runner.remove_from_whitelist(domain))

    def logs_folder(self) -> str:
        return str(self.runner.logs_path)

    def open_logs_folder(self) -> None:
        import os
        import subprocess
        import sys

        folder = self.logs_folder()
        os.makedirs(folder, exist_ok=True)
        if hasattr(os, "startfile"):
            os.startfile(folder)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", folder])
        else:
            subprocess.Popen(["xdg-open", folder])

    def delete_log(self, log_id: str) -> bool:
        return bool(self.runner.delete_log(log_id))

    def clear_logs(self) -> int:
        return int(self.runner.clear_all_logs())
