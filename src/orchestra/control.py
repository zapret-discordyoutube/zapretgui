"""Оркестратор для страниц программы: одно место, через которое интерфейс видит и меняет оркестратор.

Без Qt: страницы зовут эти функции в фоне (orchestra.ui.background) и рисуют результат.
Всё, что знает оркестратор, лежит в его базе (orchestra.native_store); работающий движок
сообщает о новом событиями (OrchestraRunner.output_callback / event_callback).
Решения пользователя (закрепить, запретить, забыть сайт) пишутся в базу, пока движок
остановлен: при работающем движке он перезапускается (его память сохраняется при выходе).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from orchestra.defaults import ASKEY_ALL
from orchestra.native_store import normalize_host
from orchestra.status import provider_down_since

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
class BanRow:
    host: str
    pool: str
    strategy: str
    title: str = ""     # название стратегии из каталога; у неизвестной — её же имя
    family: str = ""    # способ обхода для значка (profile.strategy_families)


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
    apps: tuple[str, ...] = ()   # программы, которые открывали сайт (chrome.exe, игра), последние сначала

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
    provider_down_since: float = 0.0  # молчат и сайты, которым обход не нужен; 0 — всё в порядке


@dataclass
class Settings:
    lock_successes: int
    unlock_fails: int
    debug_log: bool
    whitelist_user: list[str] = field(default_factory=list)
    whitelist_system: list[str] = field(default_factory=list)
    programs_mode: str = "off"
    programs: list[str] = field(default_factory=list)
    heavy_direct: bool = True
    knowledge_copy: object = None  # orchestra.knowledge_copy.KnowledgeCopy или None


_ACTIONS = {
    "pin": "закрепил стратегию", "unpin": "снял закрепление", "ban": "запретил стратегию", "unban": "снял запрет",
    "forget": "забыл сайт", "reset": "сбросил обучение", "clear_bans": "снял все запреты",
    "bring_back": "вернул прежние знания",
}


def _note_action(name: str) -> None:
    """Что человек поменял руками: без этого «все сайты вдруг учатся заново» в отчёте не отличить от потери базы
    (ZAP-0488 2026-12-22). Сайт и стратегия в отчёт не идут."""
    from log.log import log
    from reports.public import submit_feature

    log(f"Оркестратор: человек {_ACTIONS[name]}, движок применит это после перезапуска", "INFO")
    submit_feature("orchestra", "action", name)


def _forget_all(store) -> None:
    import sqlite3

    from log.log import log
    from orchestra import knowledge_copy

    try:
        knowledge_copy.save(store, knowledge_copy.RESET)
    except (OSError, sqlite3.Error) as error:  # человек просил сбросить: сбрасываем и без копии
        log(f"Знания оркестратора перед сбросом не сохранились в копию: {error}", "WARNING")
    store.clear_learned()


class OrchestraService:
    def __init__(self, runner):
        self.runner = runner

    # ---- чтение -------------------------------------------------------------------------

    def version(self) -> tuple:
        store = getattr(self.runner, "store", None)
        return store.version() if store is not None and hasattr(store, "version") else (time.time(),)

    def overview(self) -> Overview:
        runner = self.runner
        sites, locked, user_locked = runner.store.counts()
        counts = dict(getattr(runner, "session_counts", {}) or {})
        return Overview(
            running=bool(runner.is_running()),
            sites=sites,
            locked=locked,
            user_locked=user_locked,
            session_successes=int(counts.get("success", 0)),
            session_failures=int(counts.get("fail", 0)),
            session_locks=int(counts.get("lock", 0)),
            last_error=str(getattr(runner, "last_start_error", "") or ""),
            provider_down_since=provider_down_since(runner),
        )

    def sites(self) -> list[SiteRow]:
        # SQLite chooses the shown strategy of each site (store.site_rows): Python only wraps the rows
        store = self.runner.store
        blocks = store.user_blocks()
        apps_for = getattr(self.runner, "apps_for", None) or (lambda _pool, _host: ())
        rows = [
            SiteRow(
                host=host,
                pool=pool,
                strategy=strategy,
                locked=bool(locked),
                user_locked=bool(user_locked),
                successes=int(ok),
                failures=int(fail),
                banned=tuple(blocks.get(pool, {}).get(host, [])),
                apps=apps_for(pool, host),
            )
            for pool, host, strategy, locked, user_locked, ok, fail in store.site_rows()
        ]
        rows.sort(key=lambda row: (not row.locked, row.host, row.pool))
        return rows

    def strategy_stats(self, host: str, pool: str) -> list[tuple[str, int, int]]:
        """Все стратегии, которые пробовали для сайта: (id, успехи, неудачи), лучшие сверху."""
        per = self.runner.store.host_stats().get(pool, {}).get(normalize_host(host), {})
        return sorted(((sid, st.successes, st.failures) for sid, st in per.items()), key=lambda x: (-(x[1] / max(1, x[1] + x[2])), -x[1]))

    def pool_strategies(self, pool: str) -> list[tuple[str, str]]:
        return list(self.runner.pool_strategies(pool))

    def settings(self) -> Settings:
        from orchestra import knowledge_copy
        from orchestra.orchestra_runner import DEFAULT_WHITELIST_DOMAINS
        from settings.store import (
            get_orchestra_heavy_direct,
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
            heavy_direct=bool(get_orchestra_heavy_direct()),
            knowledge_copy=knowledge_copy.last(self.runner.store),
        )

    # ---- сети российских сервисов (страница «Белый список») -----------------------------------
    def _home_path(self):
        from orchestra.home_networks import FILE_NAME

        return self.runner.paths.shipped_lists_dir / FILE_NAME

    def home_summary(self):
        from orchestra.home_networks import summary

        return summary(self._home_path())

    def home_check(self, query: str) -> list[tuple[str, bool]]:
        """(адрес, в сетях ли российских сервисов) для адреса или имени сайта; список читается один раз."""
        from orchestra.home_networks import check, load

        home = getattr(self, "_home_set", None)
        if home is None:
            home = self._home_set = load(self._home_path())
        return check(home, query)

    def bans(self) -> list[BanRow]:
        """Запреты пользователя с названиями стратегий; встроенных запретов нет."""
        rows = [BanRow(host, pool, sid, self.runner.strategy_title(pool, sid), self.runner.strategy_family(sid)) for pool, hosts in self.runner.store.user_blocks().items() for host, ids in hosts.items() for sid in ids]
        return sorted(rows, key=lambda row: (row.host, row.pool, row.strategy))

    def logs(self) -> list[dict]:
        return list(self.runner.get_log_history())

    def log_text(self, log_id: str) -> str:
        return self.runner.get_log_content(log_id) or ""

    # ---- изменения ----------------------------------------------------------------------

    def _apply(self, change) -> bool:
        """Изменение базы: сразу без движка, иначе остановить, записать, запустить. Несколько изменений подряд идут
        одним перезапуском (runner.restart_soon)."""
        runner = self.runner
        if not runner.apply_user_change(lambda: change(runner.store)):
            return False
        return bool(runner.restart_soon())

    def pin(self, host: str, pool: str, strategy: str) -> bool:
        host = normalize_host(host)
        if not host or not strategy or pool not in ASKEY_ALL:
            raise ValueError("нужны сайт, протокол и стратегия")
        _note_action("pin")
        return self._apply(lambda store: store.set_user_lock(pool, host, strategy))

    def unpin(self, host: str, pool: str) -> bool:
        host = normalize_host(host)
        _note_action("unpin")
        return self._apply(lambda store: store.remove_lock(pool, host))

    def ban(self, host: str, pool: str, strategy: str) -> bool:
        host = normalize_host(host)
        _note_action("ban")
        return self._apply(lambda store: store.add_user_block(pool, host, strategy))

    def unban(self, host: str, pool: str, strategy: str) -> bool:
        host = normalize_host(host)
        _note_action("unban")
        return self._apply(lambda store: store.remove_user_block(pool, host, strategy))

    def forget(self, host: str, pool: str) -> bool:
        host = normalize_host(host)
        _note_action("forget")
        return self._apply(lambda store: store.forget_host(pool, host))

    def clear_learned(self) -> bool:
        _note_action("reset")
        return self._apply(_forget_all)

    # ---- передача знаний на другое устройство (orchestra.knowledge_transfer) ----------------------
    def send_knowledge(self):
        from config.build_info import APP_VERSION
        from orchestra.knowledge_transfer import send

        return send(self.runner.store, version=str(APP_VERSION))

    def receive_knowledge(self, code: str):
        from orchestra.knowledge_transfer import receive

        return receive(code, self._apply)

    def bring_back_knowledge(self) -> bool:
        """Знания такие, какими были до приёма чужих или до сброса (orchestra.knowledge_copy)."""
        from orchestra import knowledge_copy

        if knowledge_copy.last(self.runner.store) is None:
            raise ValueError("Копии прежних знаний нет")
        _note_action("bring_back")
        return self._apply(knowledge_copy.bring_back)

    def clear_bans(self) -> bool:
        _note_action("clear_bans")
        return self._apply(lambda store: store.clear_user_blocks())

    def set_rules(self, lock_successes: int, unlock_fails: int) -> bool:
        from settings.store import set_orchestra_lock_successes, set_orchestra_unlock_fails

        set_orchestra_lock_successes(max(1, min(10, int(lock_successes))))
        set_orchestra_unlock_fails(max(1, min(10, int(unlock_fails))))
        # the engine reads them at start
        return bool(self.runner.is_running() and self.runner.restart_soon())

    def set_programs(self, mode: str, programs) -> bool:
        """Which programs the orchestrator handles: off / only / skip and the exe names; applied at the next start."""
        from profile.program_lists import normalize_programs
        from settings.store import set_orchestra_settings

        names = list(normalize_programs(programs))
        mode = mode if mode in ("only", "skip") and names else "off"
        set_orchestra_settings({"programs_mode": mode, "programs": names})
        return bool(self.runner.is_running() and self.runner.restart_soon())

    def set_debug_log(self, enabled: bool) -> None:
        from settings.store import set_orchestra_keep_debug_file

        set_orchestra_keep_debug_file(bool(enabled))
        self.runner.set_keep_debug_file(bool(enabled))

    def set_heavy_direct(self, enabled) -> bool:
        """Тяжёлые передачи к серверам, которым обход не нужен, идут мимо движка. Движок читает это при запуске."""
        from settings.store import set_orchestra_heavy_direct

        if isinstance(enabled, str):
            if enabled.strip().casefold() not in ("on", "off"):
                raise ValueError("нужно on или off")
            enabled = enabled.strip().casefold() == "on"
        set_orchestra_heavy_direct(bool(enabled))
        return bool(self.runner.is_running() and self.runner.restart_soon())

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
