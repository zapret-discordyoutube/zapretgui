"""Встроенный шифрованный DNS не работает, а адаптеры спрашивают имена только у него: человек сидит без сайтов.

Служба «ZapretDnsCrypt» живёт сама по себе: упала — Windows поднимает её снова. Но её выключают «оптимизаторы», её файл
удаляет антивирус, она не запускается (отчёты 22.0.1.110–152: ошибки 5 и 1058, выход 0xC0000005). До 22.0.1.154 программа
пробовала поднять её один раз, при своём запуске, и при неудаче оставляла на адаптерах 127.0.0.1, где никто не отвечает.

``EngineWatch.step`` зовёт поток запасного DNS (main.post_startup_dns_spare). Служба не работает и дважды подряд нет ответа —
поднять её заново. Служба работает, но молчит три минуты: серверы этого режима закрыты на линии (человек сменил сеть). В обоих
случаях, если интернет при этом есть, адаптерам возвращается автоматический DNS, и человеку об этом говорят. Интернета нет или
Windows имена всё же разбирает (по IPv6, другим адаптером) — ничего не меняется.

Обход остановлен — ждать три минуты незачем: провайдер закрывает и серверы шифрованного DNS, у многих они открываются только
через обход (отчёты 22.0.1.155: DNS замолкал через 3 минуты после «Остановить»). Причина тогда названа своя.

Замена временная, выбор остаётся за человеком: адаптеры запоминаются (settings dns.engine_lost), и движок, ответивший два раза подряд,
получает их назад. Первые отчёты 22.0.1.154 (12 человек за час): серверы молчали по-настоящему, но после короткого сбоя человек
оставался без шифрования насовсем.
"""

from __future__ import annotations

from collections.abc import Callable

from log.log import log

SILENT_TIMES = 2
SILENT_TIMES_RUNNING = 6  # движок сам перебирает серверы: ему время дольше
ANSWER_S = 4.0
NO_BYPASS = "обход остановлен, а без него провайдер может закрывать серверы шифрованного DNS"

__all__ = ["EngineWatch"]


def _answers() -> bool:
    from dns.local_proxy_config import LISTEN_IPV4
    from dns.local_proxy_windows import answers
    from dns.spare import fresh_names

    # Каждый раз новое имя: известное движок отдаёт из кэша, а при закрытых серверах — и просроченное (win10, 01.01.2027).
    return any(answers(LISTEN_IPV4, name, timeout_s=ANSWER_S) for name in fresh_names())


def _running() -> bool:
    from dns.local_proxy import SERVICE_NAME
    from dns.local_proxy_windows import service_state

    return service_state(SERVICE_NAME) == "running"


def _resolves() -> bool:
    from dns.spare import system_resolves

    return system_resolves()


def _internet() -> bool:
    from hosts.relay_check import internet_reachable

    return internet_reachable()


class EngineWatch:
    def __init__(self, *, adapters: Callable[[], tuple], repair: Callable[[], str], reset: Callable[[list[str]], object], lock,
                 tell: Callable[[str], None] = lambda _why: None, answers: Callable[[], bool] = _answers,
                 running: Callable[[], bool] = _running, internet: Callable[[], bool] = _internet,
                 resolves: Callable[[], bool] = _resolves, lost: Callable[[], list[str]] = list, remember: Callable[[list[str]], None] = lambda _guids: None,
                 give_back: Callable[[list[str]], int] = lambda _guids: 0, bypass: Callable[[], bool] = lambda: True) -> None:
        self._adapters, self._repair, self._reset, self._lock, self._tell = adapters, repair, reset, lock, tell
        self._answers, self._running, self._internet = answers, running, internet
        self._resolves, self._lost, self._remember, self._give_back = resolves, lost, remember, give_back
        self._bypass = bypass
        self._silent = self._alive = 0

    def _bring_back(self, guids: list[str]) -> bool:
        """Адаптеры стоят на автоматическом DNS вместо движка: ожил — вернуть их ему. False — уже ответил, спросить снова скоро."""
        self._alive = self._alive + 1 if self._answers() else 0
        if self._alive < SILENT_TIMES:
            return not self._alive
        with self._lock:
            count = self._give_back(guids)
            self._remember([])
        self._alive = 0
        log("DNS: встроенный шифрованный DNS снова отвечает" + (f" и вернулся на адаптеры ({count})" if count else ", но DNS уже выбран другой"), "INFO")
        from reports import features

        features.dns_engine_lost("back", reset=bool(count))
        return True

    def step(self) -> bool:
        """True — всё в порядке или движком никто не пользуется; False — он молчит, спросить снова скоро."""
        lost = self._lost()
        if lost and not self._adapters():
            return self._bring_back(lost)
        if not self._adapters() or self._answers():
            self._silent = 0
            return True
        self._silent += 1
        if self._silent < SILENT_TIMES:
            return False
        running = self._running()
        bypass = self._bypass()
        if running and bypass and self._silent < SILENT_TIMES_RUNNING:
            return False
        with self._lock:
            adapters = self._adapters()
            if not adapters:
                self._silent = 0
                return True
            said = "серверы этого режима не отвечают на этой линии" if bypass else NO_BYPASS
            if not running:
                log("DNS: встроенный шифрованный DNS не работает, а адаптеры спрашивают имена у него — поднимаю заново", "INFO")
                said = self._repair()
            if self._answers():
                self._silent = 0
                return True
            if not self._internet() or self._resolves():
                return False
            self._remember([item.guid for item in adapters])  # раньше замены: оборванная посередине программа вспомнит, что вернуть
            names = ", ".join(f"«{item.name}»" for item in adapters)
            result = self._reset([item.guid for item in adapters])
            done = bool(getattr(result, "success", False))
            log(f"DNS: встроенный шифрованный DNS {'молчит' if running else 'не поднялся'} ({said or 'причина не названа'}); {names}: "
                + ("вернулся автоматический DNS, чтобы сайты открывались" if done else f"автоматический DNS не встал: {getattr(result, 'message', '')}"),
                "WARNING")
            from reports import features

            features.dns_engine_lost("silent" if running else "stopped", reset=done, bypass=bypass)
            self._silent = 0
        if done:
            self._tell(said)
        return True
