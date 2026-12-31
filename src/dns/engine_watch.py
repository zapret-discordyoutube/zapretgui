"""Встроенный шифрованный DNS не работает, а адаптеры спрашивают имена только у него: человек сидит без сайтов.

Служба «ZapretDnsCrypt» живёт сама по себе: упала — Windows поднимает её снова. Но её выключают «оптимизаторы», её файл
удаляет антивирус, она не запускается (отчёты 22.0.1.110–152: ошибки 5 и 1058, выход 0xC0000005). До 22.0.1.154 программа
пробовала поднять её один раз, при своём запуске, и при неудаче оставляла на адаптерах 127.0.0.1, где никто не отвечает.

``EngineWatch.step`` зовёт поток запасного DNS (main.post_startup_dns_spare). Служба не работает и дважды подряд нет ответа —
поднять её заново. Служба работает, но молчит три минуты: серверы этого режима закрыты на линии (человек сменил сеть). В обоих
случаях, если интернет при этом есть, адаптерам возвращается автоматический DNS, и человеку об этом говорят. Интернета нет —
ничего не меняется: без него не ответил бы никакой DNS.
"""

from __future__ import annotations

from collections.abc import Callable

from log.log import log

SILENT_TIMES = 2
SILENT_TIMES_RUNNING = 6  # движок сам перебирает серверы: ему время дольше

__all__ = ["EngineWatch"]


def _answers() -> bool:
    from dns.local_proxy_config import LISTEN_IPV4
    from dns.local_proxy_windows import answers

    return answers(LISTEN_IPV4)


def _running() -> bool:
    from dns.local_proxy import SERVICE_NAME
    from dns.local_proxy_windows import service_state

    return service_state(SERVICE_NAME) == "running"


def _internet() -> bool:
    from hosts.relay_check import internet_reachable

    return internet_reachable()


class EngineWatch:
    def __init__(self, *, adapters: Callable[[], tuple], repair: Callable[[], str], reset: Callable[[list[str]], object], lock,
                 tell: Callable[[str], None] = lambda _why: None, answers: Callable[[], bool] = _answers,
                 running: Callable[[], bool] = _running, internet: Callable[[], bool] = _internet) -> None:
        self._adapters, self._repair, self._reset, self._lock, self._tell = adapters, repair, reset, lock, tell
        self._answers, self._running, self._internet = answers, running, internet
        self._silent = 0

    def step(self) -> bool:
        """True — всё в порядке или движком никто не пользуется; False — он молчит, спросить снова скоро."""
        if not self._adapters() or self._answers():
            self._silent = 0
            return True
        self._silent += 1
        if self._silent < SILENT_TIMES:
            return False
        running = self._running()
        if running and self._silent < SILENT_TIMES_RUNNING:
            return False
        with self._lock:
            adapters = self._adapters()
            if not adapters:
                self._silent = 0
                return True
            said = "серверы этого режима не отвечают на этой линии"
            if not running:
                log("DNS: встроенный шифрованный DNS не работает, а адаптеры спрашивают имена у него — поднимаю заново", "INFO")
                said = self._repair()
            if self._answers():
                self._silent = 0
                return True
            if not self._internet():
                return False
            names = ", ".join(f"«{item.name}»" for item in adapters)
            result = self._reset([item.guid for item in adapters])
            done = bool(getattr(result, "success", False))
            log(f"DNS: встроенный шифрованный DNS {'молчит' if running else 'не поднялся'} ({said or 'причина не названа'}); {names}: "
                + ("вернулся автоматический DNS, чтобы сайты открывались" if done else f"автоматический DNS не встал: {getattr(result, 'message', '')}"),
                "WARNING")
            from reports import features

            features.dns_engine_lost("silent" if running else "stopped", reset=done)
            self._silent = 0
        if done:
            self._tell(said)
        return True
