"""Запасной DNS: пока Zapret DNS молчит, на адаптерах временно стоит другой сервер (владелец 2026-12-26).

Зачем. У кого выбран Zapret DNS, тот спрашивает у него адреса всех сайтов. Сервер лёг (25.11 и 26.12.2026) или его
закрыл провайдер — компьютер не узнаёт ни одного адреса, и это выглядит как пропавший интернет.

Что делает ``SpareWatch.step`` (зовёт main.post_startup_dns_spare; ответ — через сколько секунд звать снова):

1. Zapret DNS стоит на адаптерах — спрашивает его настоящим запросом DoH. На адаптерах другой сервер — в сеть не ходит.
2. Три молчания подряд — ещё не повод: сначала Windows сама должна не суметь разобрать имя (``system_resolves``), а
   интернет при этом быть (``internet``). Без этого программа меняла бы DNS из-за оборванной сети или брандмауэра,
   который закрыл сеть только ей.
3. Ставит первый ответивший сервер из ``SPARE_SERVERS``, а если не ответил ни один — «Автоматически», тем же путём, что
   и плитка страницы (dns.apply_choice). Какой сервер и на каких адаптерах — в настройках (dns.spare): перезапуск
   программы и перезагрузка возврата не отменяют.
4. Zapret DNS снова отвечает две минуты подряд — возвращает его на те же адаптеры. Сервер, который падает и
   поднимается, возвращается не раньше чем через полчаса спокойной работы.

Выбор человека главнее: поставил на адаптер другой сервер сам — адаптер из записи уходит, и программа его не трогает
(``forget`` и сверка перед каждым возвратом). Адаптер, которого сейчас не видно (сеть при включении компьютера ещё не
поднялась, Wi-Fi вынут), выбором не считается: запись о нём остаётся GONE_S. Работает только запущенная программа:
закрытая DNS не меняет.
"""

from __future__ import annotations

import socket
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from config import zapret_dns
from log.log import log

__all__ = ["AUTO", "SPARE_SERVERS", "SpareEvent", "SpareState", "SpareWatch", "adapters_on_zapret", "current", "forget",
           "is_enabled", "set_enabled", "system_resolves"]

# «Сервер» записи, когда не ответил ни один запасной: DNS выдаёт роутер или провайдер.
AUTO = "auto"
# Без подмены ответов и с шифрованием, известные; порядок — предпочтение. Российских нет: запрещённые сайты они не отдают.
SPARE_SERVERS = ("Quad9", "Dns.SB", "DNS4EU", "CZ.NIC", "OpenDNS", "Cloudflare", "Google DNS")

IDLE_S = 300.0  # Zapret DNS не выбран: только взглянуть на адаптеры
WATCH_S = 120.0  # отвечает
BUSY_S = 20.0  # шлюз проб занят проверкой человека или нет интернета
DOWN_S = 300.0  # стоит запасной, Zapret DNS молчит
CONFIRM_S = 60.0  # Zapret DNS ожил: убедиться, что надолго
SILENT_TIMES = 3
SILENT_PAUSE_S = 5.0
CALM_S = 120.0
CALM_AFTER_RELAPSE_S = 1800.0
RELAPSE_S = 6 * 3600.0
GONE_S = 7 * 24 * 3600.0  # столько помнится адаптер, которого не видно


@dataclass(frozen=True, slots=True)
class SpareState:
    """Запись о запасном DNS. Стоит он сейчас, когда есть адаптеры."""

    server: str = ""
    adapters: tuple[str, ...] = ()
    since: float = 0.0
    returned_at: float = 0.0

    @property
    def active(self) -> bool:
        return bool(self.server and self.adapters)


@dataclass(frozen=True, slots=True)
class SpareEvent:
    """Что сказать человеку: kind — «on» (встал запасной) или «back» (вернулся Zapret DNS)."""

    kind: str
    server: str
    seconds: float = 0.0


def current() -> SpareState:
    from settings.store import get_dns_spare

    raw = get_dns_spare()
    return SpareState(str(raw.get("server") or ""), tuple(raw.get("adapters") or ()), float(raw.get("since") or 0.0),
                      float(raw.get("returned_at") or 0.0))


def _save(state: SpareState) -> None:
    from settings.store import set_dns_spare

    set_dns_spare(server=state.server, adapters=list(state.adapters), since=state.since, returned_at=state.returned_at)


def is_enabled() -> bool:
    from settings.store import get_dns_spare_enabled

    return bool(get_dns_spare_enabled())


def set_enabled(value: bool) -> bool:
    from settings.store import set_dns_spare_enabled

    return bool(set_dns_spare_enabled(bool(value)))


def forget(adapters, *, returned_at: float | None = None) -> bool:
    """Этим адаптерам сервер выбрал человек (или вернулся Zapret DNS): запасной для них больше не помнится."""
    state = current()
    if not state.active:
        return False
    gone = {str(item) for item in adapters or ()}
    left = tuple(item for item in state.adapters if item not in gone)
    if left == state.adapters:
        return False
    _save(SpareState(state.server if left else "", left, state.since if left else 0.0,
                     state.returned_at if returned_at is None else returned_at))
    return True


def adapters_on_zapret(state) -> tuple[str, ...]:
    """GUID адаптеров, на которых стоит только Zapret DNS: адресами или через встроенный шифрованный DNS."""
    from dns import zapret_dns_server
    from dns.dns_providers import ZAPRET_DNS_PROVIDER_NAME
    from dns.page_plans import LOCAL_PROXY_ADDRESSES

    own = {*zapret_dns_server.active_ipv4(), *zapret_dns.IPV4}
    by_engine = state.local_proxy_server == ZAPRET_DNS_PROVIDER_NAME
    found = []
    for adapter in state.adapters:
        addresses = {*adapter.static_ipv4, *adapter.static_ipv6}
        if addresses and (addresses <= own or (by_engine and addresses <= LOCAL_PROXY_ADDRESSES)):
            found.append(adapter.guid)
    return tuple(found)


def _providers(state) -> dict:
    from dns.custom_servers import build_dns_providers_with_custom
    from dns.dns_providers import DNS_PROVIDERS

    return build_dns_providers_with_custom(DNS_PROVIDERS, state.custom_servers)


def _still_on(state, server: str, guids) -> tuple[str, ...]:
    """Те из адаптеров, на которых по-прежнему стоит поставленный программой сервер."""
    from dns.page_plans import describe_adapter_dns

    providers, wanted, found = _providers(state), set(guids), []
    for adapter in state.adapters:
        if adapter.guid not in wanted:
            continue
        plan = describe_adapter_dns(adapter, providers, state.local_proxy_mode, state.local_proxy_server)
        if (plan.kind == "auto") if server == AUTO else (plan.provider == server):
            found.append(adapter.guid)
    return tuple(found)


def _changed_by_person(state, server: str, guids) -> tuple[str, ...]:
    """Те из адаптеров, на которых точно стоит уже другой DNS.

    Не виден или не прочитан — не ответ. До 22.0.1.123 такой адаптер считался сменённым, и Zapret DNS на него не
    возвращался (отчёты 26.12.2026: компьютер включили вечером, сервер отвечает, а на адаптере так и стоит Quad9)."""
    providers, mine, found = _providers(state), set(_still_on(state, server, guids)), []
    spare_addresses = {str(item) for group in providers.values() for name, data in group.items() if name == server for item in data.get("ipv4") or ()}
    for adapter in state.adapters:
        if adapter.guid not in guids or adapter.guid in mine:
            continue
        if not adapter.is_automatic or (adapter.auto_ipv4 and not spare_addresses & set(adapter.auto_ipv4)):
            found.append(adapter.guid)
    return tuple(found)


def zapret_answers() -> bool:
    """Отвечает ли сервер на настоящий запрос DoH (имя знает только он сам, чужой ответ не засчитается)."""
    from dns.zapret_dns_server import active_ipv4, learn_relay

    return learn_relay(active_ipv4()) is not None


def server_answers(data: dict, *, encrypted: bool) -> bool:
    from dns.reachability import check_servers

    addresses = [str(item) for item in data.get("ipv4") or ()][:2]
    if not addresses:
        return False
    reach = check_servers(addresses, [], {item: str(data.get("doh") or "") for item in addresses} if encrypted else None)
    return not reach.blocked and not (encrypted and reach.doh_closed)


# Любое имя внутри этих зон существует, поэтому случайное имя не лежит ни в одном кэше, а ответ на него есть всегда.
_ANY_NAME_ZONES = ("github.io", "vercel.app")
RESOLVE_TIMEOUT_S = 20.0


def fresh_names() -> tuple[str, ...]:
    """Имена, которых ещё никто не спрашивал: ответ на них приходит только с живого сервера."""
    return tuple(f"z{uuid.uuid4().hex[:12]}.{zone}" for zone in _ANY_NAME_ZONES)


def system_resolves() -> bool:
    """Разбирает ли имена сама Windows — тем же путём, что и браузер."""
    answered = threading.Event()
    left = threading.Semaphore(0)

    def ask(name: str) -> None:
        try:
            socket.getaddrinfo(name, 443, type=socket.SOCK_STREAM)
            answered.set()
        except OSError:
            pass
        finally:
            left.release()

    names = fresh_names()
    for name in names:
        threading.Thread(target=ask, args=(name,), name="dns-spare-resolve", daemon=True).start()
    until = time.monotonic() + RESOLVE_TIMEOUT_S
    for _name in names:
        if not left.acquire(timeout=max(0.0, until - time.monotonic())) or answered.is_set():
            break
    return answered.is_set()


def _internet() -> bool:
    from hosts.relay_check import internet_reachable

    return internet_reachable()


def _permit():
    from utils.probe_gate import DNS_SPARE, try_background

    return try_background(DNS_SPARE)


class SpareWatch:
    """Наблюдение за Zapret DNS. ``apply`` — применение плитки целиком (dns.apply_choice), ``lock`` — одно на программу."""

    def __init__(
        self,
        *,
        load_state: Callable[[], object],
        apply: Callable[..., dict],
        lock,
        tell: Callable[[SpareEvent], None] = lambda _event: None,
        answers: Callable[[], bool] = zapret_answers,
        server_answers: Callable[..., bool] = server_answers,
        resolves: Callable[[], bool] = system_resolves,
        internet: Callable[[], bool] = _internet,
        permit: Callable[[], object] = _permit,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._load_state, self._apply, self._lock, self._tell = load_state, apply, lock, tell
        self._answers, self._server_answers, self._resolves, self._internet = answers, server_answers, resolves, internet
        self._permit, self._clock, self._sleep = permit, clock, sleep
        self._alive_since: float | None = None
        self._told_resolves = False
        self._told_gone = False

    def step(self) -> float:
        spare = current()
        if spare.active:
            delay = self._while_spare(spare)
            if delay is not None:
                return delay
        if not is_enabled() or not adapters_on_zapret(self._load_state()):
            return IDLE_S
        permit = self._permit()
        if permit is None:
            return BUSY_S
        with permit:
            if not self._silent(self._answers):
                self._told_resolves = False
                return WATCH_S
            if self._resolves():
                # сервер молчит только программе (или отвечает другой DNS): у человека сайты открываются
                if not self._told_resolves:
                    self._told_resolves = True
                    log("Zapret DNS не ответил программе, но Windows имена разбирает: DNS не меняется", "INFO")
                    from reports import features

                    features.dns_spare("not_needed", "")
                return WATCH_S
            if not self._internet():
                return BUSY_S
            log("Zapret DNS молчит, Windows имена не разбирает, а интернет есть: ищу запасной DNS", "INFO")
            return self._switch(adapters_on_zapret, skip=(), since=self._clock())

    def _silent(self, answers: Callable[[], bool]) -> bool:
        for attempt in range(SILENT_TIMES):
            if attempt:
                self._sleep(SILENT_PAUSE_S)
            if answers():
                return False
        return True

    # ---- запасной уже стоит

    def _while_spare(self, spare: SpareState) -> float | None:
        """None — запасного сейчас нет ни на одном видимом адаптере: дальше обычное наблюдение."""
        state = self._load_state()
        mine = _still_on(state, spare.server, spare.adapters)
        if len(mine) < len(spare.adapters):
            gone = set(spare.adapters) - set(mine)
            changed = set(_changed_by_person(state, spare.server, spare.adapters))
            if self._clock() - spare.since > GONE_S:
                changed = gone
            forget(changed)
            if not mine and changed == gone:
                log("Запасной DNS больше не нужен: на адаптерах уже другой сервер", "INFO")
                from reports import features

                features.dns_spare("forgotten", spare.server)
                return IDLE_S
            if not mine:
                if not self._told_gone:
                    self._told_gone = True
                    log(f"Запасной DNS {spare.server}: адаптер, на котором он стоит, сейчас не виден — Zapret DNS вернётся, когда он появится", "INFO")
                return None
        self._told_gone = False
        permit = self._permit()
        if permit is None:
            return BUSY_S
        with permit:
            now = self._clock()
            # ответ уже был: один потерянный вопрос не начинает двухминутное ожидание сначала
            if self._answers() or (self._alive_since is not None and not self._silent(self._answers)):
                if self._alive_since is None:
                    self._alive_since = now
                relapse = 0 < now - spare.returned_at < RELAPSE_S
                if now - self._alive_since < (CALM_AFTER_RELAPSE_S if relapse else CALM_S):
                    return CONFIRM_S
                return self._bring_back(spare)
            self._alive_since = None
            if spare.server == AUTO or not self._silent(lambda: self._spare_answers(spare)):
                return DOWN_S
            if self._resolves() or not self._internet():
                return DOWN_S
            log(f"Запасной DNS {spare.server} тоже замолчал: ищу другой", "INFO")
            return self._switch(lambda state: _still_on(state, spare.server, mine), skip=(spare.server,), since=spare.since)

    def _spare_answers(self, spare: SpareState) -> bool:
        from dns import doh_switch

        state = self._load_state()
        data = self._server(state, spare.server)
        if data is None:
            return False
        return self._server_answers(data, encrypted=doh_switch.tile_encrypts(
            data, doh_supported=state.doh_supported, doh_enabled=state.doh_enabled))

    # ---- смена

    @staticmethod
    def _server(state, name: str) -> dict | None:
        return next((dict(group[name]) for group in _providers(state).values() if name in group), None)

    def _put(self, state, name: str, adapters: tuple[str, ...]) -> bool:
        """Ставит сервер на адаптеры; True — встал хотя бы на один."""
        from dns import doh_switch

        if name == AUTO:
            result = self._apply(action="auto", adapters=list(adapters))
        else:
            data = self._server(state, name)
            switch = {"doh_supported": state.doh_supported, "doh_enabled": state.doh_enabled}
            if data is None or doh_switch.refusal(data, **switch):
                return False
            result = self._apply(action="provider", adapters=list(adapters), name=name, data=data,
                                 ipv6_available=state.ipv6_available, proxy_mode=doh_switch.proxy_mode(data, **switch))
        plan = (result or {}).get("plan")
        return bool(getattr(plan, "valid", True) and int(getattr(plan, "success_count", 0) or 0))

    def _switch(self, choose_adapters, *, skip: tuple[str, ...], since: float) -> float:
        from dns import doh_switch
        from reports import features

        state = self._load_state()
        switch = {"doh_supported": state.doh_supported, "doh_enabled": state.doh_enabled}
        returned_at = current().returned_at
        for name in (*(item for item in SPARE_SERVERS if item not in skip), AUTO):
            if name != AUTO:
                data = self._server(state, name)
                if data is None or not self._server_answers(data, encrypted=doh_switch.tile_encrypts(data, **switch)):
                    log(f"Запасной DNS: {name} не ответил", "INFO")
                    continue
            with self._lock:
                # пока шёл поиск, человек мог сам поставить другой сервер: его выбор не трогается
                adapters = choose_adapters(self._load_state())
                if not adapters:
                    return IDLE_S
                # запись раньше смены: оборванная на середине программа иначе не вспомнила бы, что вернуть
                _save(SpareState(name, tuple(dict.fromkeys((*adapters, *self._unseen(name)))), since, returned_at))
                if not self._put(state, name, tuple(adapters)):
                    forget(adapters)
                    continue
            self._alive_since = None
            log(f"DNS: вместо Zapret DNS временно стоит {'автоматический DNS' if name == AUTO else name} (адаптеров: {len(adapters)})", "INFO")
            features.dns_spare("on", name)
            self._tell(SpareEvent("on", name))
            return DOWN_S
        log("Запасной DNS не поставлен: ни один сервер не встал", "WARNING")
        features.dns_spare("failed", "")
        return DOWN_S

    def _unseen(self, server: str) -> tuple[str, ...]:
        """Адаптеры прежней записи, которых не видно: запись о них живёт дальше, если сервер тот же."""
        old = current()
        seen = {item.guid for item in self._load_state().adapters}
        return tuple(item for item in old.adapters if item not in seen) if old.server == server else ()

    def _bring_back(self, spare: SpareState) -> float:
        from dns.dns_providers import ZAPRET_DNS_PROVIDER_NAME
        from reports import features

        with self._lock:
            state = self._load_state()
            adapters = _still_on(state, spare.server, spare.adapters)
            if adapters and not self._put(state, ZAPRET_DNS_PROVIDER_NAME, adapters):
                self._alive_since = None
                log("Zapret DNS отвечает, но вернуть его на адаптеры не вышло: пока остаётся запасной", "INFO")
                return DOWN_S
            now = self._clock()
            forget(adapters, returned_at=now)
        self._alive_since = None
        if adapters:
            seconds = max(0.0, now - spare.since)
            log(f"DNS: Zapret DNS снова отвечает и вернулся на адаптеры (запасной стоял {seconds / 60:.0f} мин)", "INFO")
            features.dns_spare("back", spare.server, seconds=seconds)
            self._tell(SpareEvent("back", spare.server, seconds))
        return WATCH_S
