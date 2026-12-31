"""Закрытые адреса сайтов в режимах Zapret 1 и Zapret 2 (владелец 2026-12-20: «сделай во всех режимах»).

Оркестратор сам замечает адрес, который не отвечает, и пишет сайту рабочий адрес в hosts (orchestra_runner._find_fallback).
В режимах пресетов оркестратора нет, и закрытый адрес оставался незамеченным, пока человек не запускал подбор в
BlockCheck. Этот модуль делает то же для них:

1. таблица соединений Windows (orchestra.unanswered_watch): соединение браузера ждёт ответа на SYN дольше 7 секунд;
2. адрес из файла hosts (посредник профиля) — дело hosts: его адреса перепроверяются (hosts.commands);
3. свои сети, адреса российских сервисов и посредники hosts не трогаются;
4. проба по уровням (address_fallback.probe_address): только «закрыт по IP» ведёт дальше;
5. другой рабочий адрес имени (address_fallback.find_alternative) пишется в блок «Запасные адреса» на сутки, кэш DNS
   очищается; дальше строку ведёт фоновая проверка (orchestra.fallback_watch).

Подмены адреса в движке тут нет (её делает только движок оркестратора), поэтому сайты, у которых подключение
принимается, а шифрование молчит, этот путь не видит: для них — кнопка «Записать в hosts» в подборе BlockCheck.
В режиме оркестратора модуль молчит: там работает свой путь.
"""

from __future__ import annotations

import ipaddress
import threading
import time
from collections.abc import Callable

from log.log import log
from utils.hidden_errors import hidden_error

__all__ = ["AddressGuard", "start"]

REPEAT_S = 1800  # одно имя (или адрес) — не чаще раза в полчаса


def _private(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(str(address).strip("[]"))
    except ValueError:
        return True
    return bool(ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
                or (ip.version == 4 and ip in ipaddress.ip_network("100.64.0.0/10")))


class AddressGuard:
    def __init__(
        self,
        *,
        active: Callable[[], bool],
        hosts_names: Callable[[str], list[str]] | None = None,
        recheck_hosts: Callable[[str], object] | None = None,
        is_relay: Callable[[str], bool] | None = None,
        in_hosts_block: Callable[[str], bool] | None = None,
        is_home: Callable[[str], bool] | None = None,
        busy: Callable[[], bool] | None = None,
        probe=None,
        names_on_closed=None,
        find=None,
        apply=None,
        clock: Callable[[], float] = time.monotonic,
        spawn: Callable[[Callable[[], None]], object] | None = None,
    ) -> None:
        self._active = active
        self._hosts_names, self._recheck_hosts = hosts_names, recheck_hosts
        self._is_relay, self._in_hosts_block, self._is_home, self._busy = is_relay, in_hosts_block, is_home, busy
        self._probe, self._names_on_closed, self._find, self._apply = probe, names_on_closed, find, apply
        self._clock = clock
        self._spawn = spawn or (lambda fn: threading.Thread(target=fn, name="address-guard", daemon=True).start())
        self._seen: dict[str, float] = {}

    def _throttled(self, key: str) -> bool:
        now = self._clock()
        if now - self._seen.get(key, -1e9) < REPEAT_S:
            return True
        self._seen[key] = now
        return False

    def on_event(self, event: dict) -> None:
        """Событие «unreach» из таблицы соединений: решает, искать ли сайту другой адрес."""
        if event.get("ev") != "unreach" or not self._active():
            return
        bad, host = str(event.get("ip") or ""), str(event.get("host") or "")
        if not bad or _private(bad):
            return
        app = str(event.get("app") or "").casefold()
        from winws_runtime.runtime.stale_connections import BROWSERS

        # у Telegram и игр на таких адресах сайта нет: другой адрес ищется только для браузера или известного имени
        if not host and app and app not in BROWSERS:
            return
        try:
            names = list(self._hosts_names(bad) or []) if self._hosts_names else []
        except Exception:
            hidden_error()
            names = []
        if names:
            # посредник из hosts молчит: это дело hosts — его адреса перепроверяются
            if self._recheck_hosts and not self._throttled("hosts:" + bad):
                log(f"Адрес {bad} не отвечает на соединение — сюда ведёт файл hosts ({', '.join(names)}): адреса hosts перепроверяются", "INFO")
                from reports import features

                features.dead_hosts_address(names, bad)
                self._spawn(lambda: self._recheck_hosts(bad))
            return
        if (self._is_relay and self._is_relay(bad)) or (host and self._in_hosts_block and self._in_hosts_block(host)):
            return
        if self._is_home and self._is_home(bad):
            return
        if self._throttled(host or bad):
            return
        port = int(event.get("port") or 443)
        self._spawn(lambda: self._search(host, bad, port))

    def _search(self, host: str, bad: str, port: int) -> None:
        from orchestra import address_fallback

        try:
            if self._busy and self._busy():
                return
            probe = (self._probe or address_fallback.probe_address)(bad, port=port)
            if probe.verdict != "ip_banned":
                log(f"Адрес {bad}{' (' + host + ')' if host else ''} не ответил на соединение, но проба по уровням его закрытым "
                    f"не признала ({probe.verdict}) — в hosts ничего не пишется", "INFO")
                return
            names = [host] if host else list((self._names_on_closed or address_fallback.names_on_closed_address)(bad))
            if not names:
                log(f"Адрес {bad} закрыт по IP, но имя сайта на нём не узнать — другой адрес искать не для чего", "INFO")
                return
            for name in names:
                found = (self._find or address_fallback.find_alternative)(name, bad)
                if found.ip and (self._apply or address_fallback.apply_fallback)(found):
                    log(f"Адрес {bad} закрыт по IP: для {name} взят {found.ip} — записан в hosts (блок «Запасные адреса»), "
                        "кэш DNS очищен; дальше строку ведёт фоновая проверка", "INFO")
                else:
                    log(f"Адрес {bad} закрыт по IP: другого рабочего адреса для {name} не нашлось "
                        f"(проверено с именем сайта {found.tried})", "INFO")
        except Exception as e:
            log(f"Поиск другого адреса для {host or bad} не удался: {e}", "WARNING")


def _defaults(active: Callable[[], bool]) -> AddressGuard:
    def hosts_names(ip: str) -> list[str]:
        from hosts.commands import names_on_address

        return list(names_on_address(ip) or [])

    def recheck(ip: str) -> None:
        from hosts.commands import recheck_after_unreachable

        recheck_after_unreachable(ip)

    def is_relay(ip: str) -> bool:
        from hosts.proxy_domains import get_relay_addresses

        return ip.casefold() in {str(a).strip().casefold() for a in get_relay_addresses()}

    def in_block(host: str) -> bool:
        from hosts.hosts import _iter_managed_hosts_block_rows, safe_read_hosts_file

        rows = _iter_managed_hosts_block_rows((safe_read_hosts_file() or "").splitlines(keepends=True))
        return any(str(domain).strip().casefold() == host.casefold() for domain, _ip in rows)

    home = None
    try:
        from config.runtime_layout import APPLICATION_PATHS
        from orchestra.home_networks import load as load_home

        home = load_home(APPLICATION_PATHS.shipped_lists_dir / "ipset-ru-white.txt").contains
    except Exception:
        hidden_error()

    def busy() -> bool:
        from utils.probe_gate import user_run_active

        return bool(user_run_active())

    return AddressGuard(active=active, hosts_names=hosts_names, recheck_hosts=recheck, is_relay=is_relay,
                        in_hosts_block=in_block, is_home=home, busy=busy)


def start(*, alive: Callable[[], bool], launch_method: Callable[[], str] | None = None) -> bool:
    """Наблюдение на всё время работы программы; в режиме оркестратора оно молчит (у него свой путь)."""
    from orchestra.unanswered_watch import start_watch
    from settings.mode import ORCHESTRA_MODE, normalize_launch_method

    if launch_method is None:
        def launch_method() -> str:
            from settings.store import get_strategy_launch_method

            return normalize_launch_method(get_strategy_launch_method())

    def active() -> bool:
        try:
            return launch_method() != ORCHESTRA_MODE
        except Exception:
            hidden_error()
            return False

    guard = _defaults(active)
    return start_watch(emit=guard.on_event, running=alive, known_names=lambda _address: [])
