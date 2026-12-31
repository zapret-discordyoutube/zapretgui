"""Какой DNS-профиль сервиса работает у этого человека, и чем заменить выбранный, пока он молчит.

Зачем. Посредники профилей живут недолго: 26.12.2026 за одно утро замолчали Zapret DNS, Malw.link и AstraCat, и человек сам
перебирал профиль за профилем, видя «нет ответа» («ни один из днс не отвечает»). Владелец 31.12.2026: «хостс должна сама
проверять все днс сервера и обновлять их».

Одно место решает за всю вкладку:

- **выбор** человека (профиль на плитке) не меняется никогда и лежит, где лежал (hosts.selection);
- **действующий профиль** — то, что стоит в файле: выбранный, а пока он молчит — первый из остальных, который у этого человека
  правда открывает сервис. Все, кто пишет в hosts или проверяет адреса, берут ``acting_selection``;
- **приговоры** всем профилям сервиса хранятся рядом: по ним плитка говорит, что происходит и что делать.

Профиль «открывает сервис», если посредник, на который ведёт его DNS-сервер, отвечает по TLS от имени сервиса (hosts.address_probe).
Выбранный возвращается, когда ответил в двух проверках подряд: иначе полуживой посредник переключал бы сервис туда и обратно.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Collection
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from log.log import log
from utils.hidden_errors import hidden_error

OK, SILENT, NOT_SERVED = "ok", "silent", "none"
NAMES_ASKED = 2      # имён сервиса на профиль: проверяется посредник, а не все полсотни имён ChatGPT
GOOD_TO_RETURN = 2
WORKERS = 12


@dataclass(frozen=True, slots=True)
class ServiceHealth:
    chosen: str            # для какого выбора это выяснено: сменил человек профиль — запись больше не о нём
    acting: str = ""       # чем заменён; пусто — работает выбранный или не работает ни один
    since: float = 0.0     # когда заменён
    good: int = 0          # сколько проверок подряд выбранный отвечает
    verdicts: dict[str, str] = field(default_factory=dict)


def load() -> dict[str, ServiceHealth]:
    from settings.store import get_hosts_health

    found = {}
    for name, raw in get_hosts_health().items():
        try:
            found[name] = ServiceHealth(str(raw["chosen"]), str(raw.get("acting") or ""), float(raw.get("since") or 0.0),
                                        int(raw.get("good") or 0), {str(k): str(v) for k, v in dict(raw.get("verdicts") or {}).items()})
        except (KeyError, TypeError, ValueError):
            hidden_error()
    return found


def _save(health: dict[str, ServiceHealth]) -> None:
    from settings.store import set_hosts_health

    set_hosts_health({name: {"chosen": item.chosen, "acting": item.acting, "since": item.since, "good": item.good, "verdicts": dict(item.verdicts)}
                      for name, item in health.items()})


def acting_selection(selection: dict[str, str], health: dict[str, ServiceHealth] | None = None) -> dict[str, str]:
    """Что писать в hosts: выбор человека, где молчащие профили заменены работающими."""
    health = load() if health is None else health
    return {name: item.acting if (item := health.get(name)) and item.acting and item.chosen == profile else profile
            for name, profile in dict(selection or {}).items()}


def _relay_names(rows, relays: Collection[str]) -> dict[str, list[str]]:
    names: dict[str, list[str]] = {}
    for host, address in rows:
        if str(address).strip().lower() in relays and ":" not in str(address):
            names.setdefault(str(host), []).append(str(address).strip().lower())
    return dict(list(names.items())[:NAMES_ASKED])


def judge(rows, profile_id: str, *, relays: Collection[str], ask: Callable, alive: Callable[[str, str], bool]) -> str:
    """Открывает ли профиль сервис: ``rows`` — строки каталога (имя, адрес), ``ask(профиль, имя)`` — что его сервер отдаёт сейчас."""
    names = _relay_names(rows, relays)
    if not names:
        return NOT_SERVED
    fresh = {host: [str(item).strip().lower() for item in (ask(profile_id, host) or ()) if ":" not in str(item)] for host in names}
    shared = set.intersection(*(set(items) for items in fresh.values())) if len(fresh) > 1 else set()
    for host, listed in names.items():
        # адрес, которого каталог не знает, — посредник, только если на него ведут разные имена: иначе это сам закрытый сайт
        current = [address for address in fresh[host] if address in relays or address in shared]
        if any(alive(address, host) for address in dict.fromkeys((*current, *listed))):
            return OK
    return SILENT


def examine(services: dict[str, str], *, rows_of: Callable[[str, str], list], profiles: Collection[str], relays: Collection[str],
            ask: Callable, alive: Callable[[str, str], bool]) -> dict[str, dict[str, str]]:
    """{сервис: {профиль: приговор}} — все профили каждого сервиса, разом."""
    jobs = [(name, profile_id) for name in services for profile_id in profiles]

    def one(job: tuple[str, str]) -> str:
        try:
            return judge(rows_of(*job), job[1], relays=relays, ask=ask, alive=alive)
        except Exception:
            hidden_error()
            return SILENT

    result: dict[str, dict[str, str]] = {name: {} for name in services}
    if jobs:
        with ThreadPoolExecutor(max_workers=min(WORKERS, len(jobs)), thread_name_prefix="hosts-profile-health") as pool:
            for (name, profile_id), verdict in zip(jobs, pool.map(one, jobs)):
                if verdict != NOT_SERVED:
                    result[name][profile_id] = verdict
    return result


def settle(selection: dict[str, str], verdicts: dict[str, dict[str, str]], *, now: Callable[[], float] = time.time) -> set[str]:
    """Записывает приговоры и решает, какой профиль действует. Возвращает сервисы, у которых он сменился."""
    health = {name: item for name, item in load().items() if selection.get(name) == item.chosen}
    changed: set[str] = set()
    for name, found in verdicts.items():
        chosen = selection.get(name)
        if not chosen or not found:
            continue
        old = health.get(name) or ServiceHealth(chosen)
        working = [profile_id for profile_id, verdict in found.items() if verdict == OK]
        good = old.good + 1 if chosen in working else 0
        if chosen in working and (not old.acting or good >= GOOD_TO_RETURN or old.acting not in working):
            acting = ""
        elif old.acting in working:
            acting = old.acting  # работает — не меняем: сервис не должен прыгать между двумя рабочими
        else:
            acting = next((profile_id for profile_id in working if profile_id != chosen), "")
        if acting != old.acting:
            changed.add(name)
            log(f"Hosts: {name}: " + (f"профиль {chosen} не отвечает, пока работает через {acting}" if acting
                                      else f"профиль {chosen} снова отвечает" if chosen in working else "не отвечает ни один профиль")
                + f" (проверено: {', '.join(f'{key} — {value}' for key, value in found.items())})", "INFO")
            from reports import features

            features.hosts_spare_profile(name, chosen, acting, working=chosen in working)
        health[name] = ServiceHealth(chosen, acting, (old.since if acting == old.acting else now()) if acting else 0.0, good, found)
    _save(health)
    return changed


__all__ = ["NOT_SERVED", "OK", "SILENT", "ServiceHealth", "acting_selection", "examine", "judge", "load", "settle"]
