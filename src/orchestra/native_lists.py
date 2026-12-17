"""Закреплённые и запрещённые стратегии встроенного оркестратора.

Те же операции, что у старых менеджеров (страницы и контекстное меню журнала зовут
lock/unlock/block/unblock), но стратегия — это id из каталога (строка), а хранится всё
в базе оркестратора (orchestra.native_store). Запись в базу идёт через
OrchestraRunner.apply_user_change: при работающем движке она ждёт его остановки.
"""

from __future__ import annotations

import threading
from typing import Dict, List

from orchestra.ignored_targets import is_orchestra_ignored_target
from orchestra.native_store import normalize_host

# Пулы оркестратора (ключ key= строки orchestra в шаблоне)
ASKEY_ALL = ["tls", "http", "quic", "discord", "wireguard", "mtproto", "dns", "stun", "unknown"]
TCP_ASKEYS = ["tls", "http", "mtproto"]
UDP_ASKEYS = ["quic", "discord", "wireguard", "dns", "stun", "unknown"]
PROTO_TO_ASKEY = {
    "tls": "tls",
    "http": "http",
    "udp": "quic",
    "unknown": "unknown",
    "quic": "quic",
    "discord": "discord",
    "wireguard": "wireguard",
    "mtproto": "mtproto",
    "dns": "dns",
    "stun": "stun",
}

# Стратегия «ничего не делать»: для сайтов из списка ниже она точно не поможет
PASS_STRATEGY = "pass"

# Домены для которых strategy=1 (pass) заблокирована по умолчанию - они точно заблокированы РКН
# При загрузке blocked_strategies автоматически добавляется s1 для этих доменов
DEFAULT_BLOCKED_PASS_DOMAINS = {
    # Discord
    "discord.com", "discordapp.com", "discord.gg", "discord.media", "discordapp.net",
    # YouTube / Google Video
    "youtube.com", "googlevideo.com", "ytimg.com", "yt3.ggpht.com", "youtu.be",
    "ggpht.com", "googleusercontent.com", "youtube-nocookie.com",
    # Google
    "google.com", "google.ru", "googleapis.com", "gstatic.com",
    "googleadservices.com", "googlesyndication.com", "googletagmanager.com",
    "googleanalytics.com", "google-analytics.com", "doubleclick.net",
    "dns.google", "withgoogle.com", "withyoutube.com",
    # Twitch
    "twitch.tv", "twitchcdn.net",
    # Twitter/X
    "twitter.com", "x.com", "twimg.com",
    # Instagram
    "instagram.com", "cdninstagram.com", "igcdn.com", "ig.me",
    # Facebook / Meta
    "facebook.com", "fbcdn.net", "fb.com", "fb.me",
    # WhatsApp
    "whatsapp.com", "whatsapp.net",
    # TikTok
    "tiktok.com", "tiktokcdn.com", "musical.ly",
    # Spotify
    "spotify.com", "spotifycdn.com",
    # Netflix
    "netflix.com", "nflxvideo.net",
    # Steam
    "steampowered.com", "steamcommunity.com", "steamstatic.com",
    # Roblox
    "roblox.com", "rbxcdn.com",
    # Reddit
    "reddit.com", "redd.it", "redditmedia.com",
    # GitHub
    "github.com", "githubusercontent.com",
    # Rutracker
    "rutracker.org"
}


def is_default_blocked_pass_domain(hostname: str) -> bool:
    """
    Проверяет, является ли домен дефолтно заблокированным для strategy=1.

    Args:
        hostname: Имя домена

    Returns:
        True если домен или его родительский домен в DEFAULT_BLOCKED_PASS_DOMAINS
    """
    if not hostname:
        return False
    hostname = hostname.lower().strip().rstrip('.')  # Normalize: lowercase, trim, remove trailing dots
    # Точное совпадение
    if hostname in DEFAULT_BLOCKED_PASS_DOMAINS:
        return True
    # Проверка субдоменов (cdn.discord.com -> discord.com)
    for domain in DEFAULT_BLOCKED_PASS_DOMAINS:
        if hostname.endswith("." + domain):
            return True
    return False



def normalize_askey(proto: str) -> str:
    key = str(proto or "tls").strip().lower()
    return PROTO_TO_ASKEY.get(key, key if key in ASKEY_ALL else "tls")


class NativeLocks:
    """Закреплённые сайты: {askey: {host: strategy_id}}."""

    def __init__(self, runner):
        self._runner = runner
        self._lock = threading.Lock()
        self.locked_by_askey: Dict[str, Dict[str, str]] = {key: {} for key in ASKEY_ALL}
        self.user_locked_by_askey: Dict[str, set] = {key: set() for key in ASKEY_ALL}

    def load(self) -> Dict[str, Dict[str, str]]:
        locked = {key: {} for key in ASKEY_ALL}
        user = {key: set() for key in ASKEY_ALL}
        for pool, hosts in self._runner.store.locks().items():
            if pool not in locked:
                continue
            for host, info in hosts.items():
                if is_orchestra_ignored_target(host):
                    continue
                locked[pool][host] = info.strategy
                if info.user:
                    user[pool].add(host)
        with self._lock:
            self.locked_by_askey, self.user_locked_by_askey = locked, user
        return self.locked_by_askey

    def load_soon(self) -> None:
        """После смены DPI движок сбросил много закреплений: перечитать при остановке."""
        # the engine writes its state every 10 s ; the next load (stop/start) picks it up

    def remember(self, host: str, strategy: str, askey: str) -> None:
        """Закрепление, о котором сообщил движок (уже записано им в базу)."""
        key = normalize_askey(askey)
        with self._lock:
            self.locked_by_askey[key][normalize_host(host)] = strategy

    def forget(self, host: str, askey: str) -> None:
        key = normalize_askey(askey)
        with self._lock:
            self.locked_by_askey[key].pop(normalize_host(host), None)
            self.user_locked_by_askey[key].discard(normalize_host(host))

    def lock(self, hostname: str, strategy: str, proto: str = "tls", user_lock: bool = True) -> None:
        key, host, strategy = normalize_askey(proto), normalize_host(hostname), str(strategy)
        if not host or not strategy or is_orchestra_ignored_target(host):
            return
        with self._lock:
            self.locked_by_askey[key][host] = strategy
            self.user_locked_by_askey[key].add(host)
        store = self._runner.store
        self._runner.apply_user_change(lambda: store.set_user_lock(key, host, strategy))

    def unlock(self, hostname: str, proto: str = "tls") -> None:
        key, host = normalize_askey(proto), normalize_host(hostname)
        self.forget(host, key)
        store = self._runner.store
        self._runner.apply_user_change(lambda: store.remove_lock(key, host))

    def is_user_locked(self, hostname: str, proto: str = "tls") -> bool:
        return normalize_host(hostname) in self.user_locked_by_askey[normalize_askey(proto)]

    def clear(self) -> bool:
        with self._lock:
            self.locked_by_askey = {key: {} for key in ASKEY_ALL}
            self.user_locked_by_askey = {key: set() for key in ASKEY_ALL}
        store = self._runner.store
        self._runner.apply_user_change(store.clear_locks)
        return True

    def get_all(self) -> Dict[str, str]:
        return dict(self.locked_by_askey["tls"])

    def get_all_by_askey(self, askey: str) -> Dict[str, str]:
        return dict(self.locked_by_askey.get(normalize_askey(askey), {}))


class NativeBlocks:
    """Запрещённые стратегии: {askey: {host: [strategy_id]}} ; pass для известных заблокированных сайтов — системный запрет."""

    def __init__(self, runner):
        self._runner = runner
        self._lock = threading.Lock()
        self.user_blocked_by_askey: Dict[str, Dict[str, List[str]]] = {key: {} for key in ASKEY_ALL}
        self.blocked_by_askey: Dict[str, Dict[str, List[str]]] = self._with_defaults(self.user_blocked_by_askey)

    @staticmethod
    def _with_defaults(user: Dict[str, Dict[str, List[str]]]) -> Dict[str, Dict[str, List[str]]]:
        merged = {key: {host: list(ids) for host, ids in hosts.items()} for key, hosts in user.items()}
        for domain in DEFAULT_BLOCKED_PASS_DOMAINS:
            ids = merged["tls"].setdefault(domain, [])
            if PASS_STRATEGY not in ids:
                ids.insert(0, PASS_STRATEGY)
        return merged

    def load(self):
        user = {key: {} for key in ASKEY_ALL}
        for pool, hosts in self._runner.store.user_blocks().items():
            if pool in user:
                for host, ids in hosts.items():
                    if not is_orchestra_ignored_target(host):
                        user[pool][host] = list(ids)
        with self._lock:
            self.user_blocked_by_askey = user
            self.blocked_by_askey = self._with_defaults(user)
        return self.blocked_by_askey

    def get_blocked(self, hostname: str, askey: str = "tls") -> List[str]:
        return list(self.blocked_by_askey.get(normalize_askey(askey), {}).get(normalize_host(hostname), []))

    def get_blocked_by_askey(self, askey: str) -> Dict[str, List[str]]:
        return dict(self.blocked_by_askey.get(normalize_askey(askey), {}))

    def is_default_blocked(self, hostname: str, strategy: str) -> bool:
        return str(strategy) == PASS_STRATEGY and is_default_blocked_pass_domain(hostname)

    def is_blocked(self, hostname: str, strategy: str, askey: str = "tls") -> bool:
        if self.is_default_blocked(hostname, strategy):
            return True
        return str(strategy) in self.get_blocked(hostname, askey)

    def is_user_blocked(self, hostname: str, strategy: str, askey: str = "tls") -> bool:
        key = normalize_askey(askey)
        return str(strategy) in self.user_blocked_by_askey.get(key, {}).get(normalize_host(hostname), [])

    def block(self, hostname: str, strategy: str, askey: str = "tls", user_block: bool = True) -> bool:
        key, host, strategy = normalize_askey(askey), normalize_host(hostname), str(strategy)
        if not host or not strategy or is_orchestra_ignored_target(host) or self.is_default_blocked(host, strategy):
            return False
        with self._lock:
            ids = self.user_blocked_by_askey[key].setdefault(host, [])
            if strategy not in ids:
                ids.append(strategy)
            self.blocked_by_askey = self._with_defaults(self.user_blocked_by_askey)
        locks = self._runner.locked_manager
        if locks.locked_by_askey.get(key, {}).get(host) == strategy:
            locks.forget(host, key)
        store = self._runner.store
        self._runner.apply_user_change(lambda: store.add_user_block(key, host, strategy))
        return True

    def unblock(self, hostname: str, strategy: str, askey: str | None = None) -> bool:
        host, strategy = normalize_host(hostname), str(strategy)
        keys = [normalize_askey(askey)] if askey else [k for k in ASKEY_ALL if strategy in self.user_blocked_by_askey[k].get(host, [])]
        changed = False
        for key in keys:
            with self._lock:
                ids = self.user_blocked_by_askey[key].get(host, [])
                if strategy not in ids:
                    continue
                ids.remove(strategy)
                if not ids:
                    self.user_blocked_by_askey[key].pop(host, None)
                self.blocked_by_askey = self._with_defaults(self.user_blocked_by_askey)
            store = self._runner.store
            self._runner.apply_user_change(lambda key=key: store.remove_user_block(key, host, strategy))
            changed = True
        return changed

    def clear(self) -> bool:
        with self._lock:
            self.user_blocked_by_askey = {key: {} for key in ASKEY_ALL}
            self.blocked_by_askey = self._with_defaults(self.user_blocked_by_askey)
        self._runner.apply_user_change(self._runner.store.clear_user_blocks)
        return True

    def get_all(self, askey: str = "tls") -> Dict[str, List[str]]:
        return self.get_blocked_by_askey(askey)

    def get_all_by_askey(self) -> Dict[str, Dict[str, List[str]]]:
        return {key: dict(hosts) for key, hosts in self.blocked_by_askey.items()}


def learned_data(store) -> dict:
    """Для страниц: {'tls'|'http'|'udp': {host: [strategy]}, 'history': {host: {strategy: {...}}}}."""
    locks = store.locks()
    result = {"tls": {}, "http": {}, "udp": {}, "history": {}, "lock_pools": {}}
    for pool, hosts in locks.items():
        bucket = pool if pool in ("tls", "http") else ("tls" if pool in TCP_ASKEYS else "udp")
        for host, info in hosts.items():
            result[bucket].setdefault(host, []).append(info.strategy)
            result["lock_pools"].setdefault(host, []).append(pool)
    history: dict = {}
    for pool, hosts in store.host_stats().items():
        for host, strategies in hosts.items():
            if is_orchestra_ignored_target(host):
                continue
            target = history.setdefault(host, {})
            for strategy, stat in strategies.items():
                target[strategy] = {"successes": stat.successes, "failures": stat.failures, "rate": stat.rate, "pool": pool}
    result["history"] = history
    return result
