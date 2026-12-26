"""Заглушка провайдера вместо сайта: DNS провайдера ведёт закрытое имя на свой адрес, и обход там бессилен.

Отчёты 26.12.2026: у «Интерсвязи» и «Дом.ру» аватары YouTube (yt3.ggpht.com), facebook.com, twitter.com и наш
git.zapret.moe стоят на одном адресе с чужим сертификатом. Оркестратор перебирал на нём до 394 стратегий подряд.

Заглушка узнаётся, когда браузер сам отверг сертификат (``suspect``), по трём признакам сразу:

* сертификат адреса — не для этого имени: и с именем сайта в приветствии, и без него;
* эталонные DNS (шифрованные) знают у имени другие адреса, ни один не в той же сети /16;
* настоящий адрес отвечает с сертификатом сайта. Когда на том же адресе так отвергнуты уже два разных сайта, это
  точно заглушка, и настоящему адресу достаточно принять соединение: его имя может резать фильтр, это дело стратегий.

Настоящий адрес пишется в hosts, в блок «Запасные адреса» (address_fallback.apply_fallback). Адрес заглушки помнится
KEEP_S: пока он помнится, проверка блока (fallback_watch) строку не убирает, а новый сайт на нём чинится сразу.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

__all__ = ["KEEP_S", "Stub", "StubWatch", "known_stubs"]

KEEP_S = 7 * 24 * 3600.0
REPEAT_S = 1800.0  # одно имя на одном адресе проверяется не чаще


@dataclass(frozen=True, slots=True)
class Stub:
    name: str
    bad_ip: str
    ip: str = ""  # настоящий адрес, записанный в hosts; пусто — не нашёлся или не записался


def _path() -> str:
    from config.runtime_layout import APPLICATION_PATHS

    return os.path.join(str(APPLICATION_PATHS.user_dir), "orchestra", "dns-stubs.json")


def known_stubs(path: str | None = None, *, now: float | None = None) -> frozenset[str]:
    moment = time.time() if now is None else now
    try:
        with open(path or _path(), encoding="utf-8") as stream:
            data = json.load(stream)
        return frozenset(str(ip) for ip, at in data.items() if 0 <= moment - float(at) < KEEP_S)
    except (OSError, ValueError, TypeError, AttributeError):
        return frozenset()


def _remember(ip: str, path: str | None, now: float) -> None:
    target = path or _path()
    data = {known: now for known in known_stubs(target, now=now)} | {ip: now}
    try:
        os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
        with open(target + ".tmp", "w", encoding="utf-8") as stream:
            json.dump(data, stream)
        os.replace(target + ".tmp", target)
    except OSError:
        pass


def _site(name: str) -> str:
    return ".".join(name.split(".")[-2:])


def _covers(patterns: list[str], name: str) -> bool:
    parent = name.partition(".")[2]
    return any(pattern.casefold() in (name, f"*.{parent}") for pattern in patterns)


def _same_network(first: str, second: str) -> bool:
    if (":" in first) != (":" in second):
        return False
    return first.split(":")[:2] == second.split(":")[:2] if ":" in first else first.split(".")[:2] == second.split(".")[:2]


class StubWatch:
    """Одна на запуск оркестратора. ``suspect`` зовётся из потока событий и сам ничего не ждёт."""

    def __init__(
        self,
        *,
        tell: Callable[[Stub], None],
        path: str | None = None,
        certificate: Callable[[str, str | None], list[str]] | None = None,
        resolve: Callable[[str], list[str]] | None = None,
        probe: Callable[[str, str], str] | None = None,
        apply: Callable[[str, str, str], bool] | None = None,
        spawn: Callable[[Callable[[], None]], object] | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._tell, self._path, self._clock = tell, path, clock
        self._certificate = certificate or _certificate_names
        self._resolve = resolve or _reference
        self._probe = probe or _probe
        self._apply = apply or _write
        self._spawn = spawn or (lambda work: threading.Thread(target=work, name="dns-stub", daemon=True).start())
        self._stubs = set(known_stubs(path, now=clock()))
        self._refused: dict[str, set[str]] = {}
        self._tried: dict[tuple[str, str], float] = {}
        self._lock = threading.Lock()

    def suspect(self, event: dict) -> bool:
        """Неудача соединения: True — это похоже на заглушку, и адрес проверяется в фоне."""
        name = str(event.get("sni") or event.get("host") or "").strip().casefold().removesuffix("#6").rstrip(".")
        ip = str(event.get("ip") or "").strip("[] ")
        if not name or not ip or "/" in name or "." not in name or name.replace(".", "").isdigit():
            return False
        refused = str(event.get("why") or "") == "client_alert"
        if not refused and ip not in self._stubs:
            return False
        now = self._clock()
        with self._lock:
            if refused:
                self._refused.setdefault(ip, set()).add(_site(name))
            if now - self._tried.get((name, ip), -1e9) < REPEAT_S:
                return False
            self._tried[name, ip] = now
        self._spawn(lambda: self._check(name, ip))
        return True

    def _check(self, name: str, ip: str) -> None:
        from log.log import log

        try:
            stub = self._look(name, ip)
        except Exception as exc:
            log(f"Проверка адреса {ip} на заглушку провайдера ({name}) не удалась: {exc}", "WARNING")
            return
        if stub is not None:
            self._tell(stub)

    def _look(self, name: str, ip: str) -> Stub | None:
        sure = ip in self._stubs or len(self._refused.get(ip, ())) >= 2
        named, bare = self._certificate(ip, name), self._certificate(ip, None)
        if _covers(named, name) or _covers(bare, name) or not (named or bare or sure):
            return None
        real = [address for address in self._resolve(name) if (":" in address) == (":" in ip)]
        if not real or any(_same_network(address, ip) for address in real):
            return None
        found = ""
        for address in real[:4]:
            answer = self._probe(address, name)
            if answer == "alive":
                found = address
                break
            if answer == "unknown" and sure and not found:
                found = address
        if not found and not sure:
            return None
        _remember(ip, self._path, self._clock())
        self._stubs.add(ip)
        return Stub(name, ip, found if found and self._apply(name, ip, found) else "")


def _certificate_names(ip: str, name: str | None) -> list[str]:
    from orchestra.address_fallback import certificate_info

    fields = certificate_info(ip, name)
    names = [str(value) for kind, value in fields.get("subjectAltName", ()) if kind == "DNS"]
    owner = {key: value for part in fields.get("subject", ()) for key, value in part}
    return names or ([str(owner["commonName"])] if owner.get("commonName") else [])


def _reference(name: str) -> list[str]:
    from utils.dns_reference import reference_addresses

    return reference_addresses(name, ipv6=True)


def _probe(ip: str, name: str) -> str:
    from hosts.address_probe import check_address

    return check_address(ip, name).verdict


def _write(name: str, bad: str, ip: str) -> bool:
    from orchestra.address_fallback import Fallback, apply_fallback

    return apply_fallback(Fallback(name, bad, ip))
