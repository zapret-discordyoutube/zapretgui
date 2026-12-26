"""Числа для главной страницы оркестратора: что было с сайтами за этот запуск. Без Qt и без ввода-вывода.

Владелец 2026-12-26: «сделаем больше статистики и красивой инфы, чтобы понятнее было». Считаются только сайты с именем:
проверки Tailscale, узлы раздач и игроки (адреса без имени) — не то, что человек открывает, а у них сотни «удач».

Считает поток событий движка (orchestra_runner._remember_event), страница забирает готовый снимок.
"""

from __future__ import annotations

import threading
import time
from collections import Counter, deque
from collections.abc import Callable
from dataclasses import dataclass, field

__all__ = ["HOUR_BARS", "BAR_S", "Bar", "SessionStats", "SessionView", "SiteLine"]

BAR_S = 120  # столбик графика — две минуты
HOUR_BARS = 30
MAX_SITES = 3000
TROUBLE_S = 900.0  # сайт, который человек больше не открывает, через четверть часа уходит из «не открываются»
NAMED_POOLS = frozenset({"tls", "http", "quic", "discord", "mtproto"})


@dataclass(frozen=True)
class Bar:
    start: float
    opened: int
    failed: int


@dataclass(frozen=True)
class SiteLine:
    host: str
    count: int  # удач (часто открываете) или неудач подряд (не открываются)
    ms: int = 0
    bypass: bool = True
    app: str = ""
    why: str = ""
    short: str = ""  # то же двумя словами, для строки рядом с именем


@dataclass(frozen=True)
class SessionView:
    opened: int = 0
    failed: int = 0
    sites: int = 0
    bypassed: int = 0
    answer_ms: int = 0
    seconds: int = 0
    bars: tuple[Bar, ...] = ()
    favourites: tuple[SiteLine, ...] = ()
    troubled: tuple[SiteLine, ...] = ()

    @property
    def percent(self) -> int:
        total = self.opened + self.failed
        if not total:
            return 0
        # 99,8 % — ещё не «всё»: сто показывается, только когда неудач не было
        return 100 if not self.failed else min(99, round(100 * self.opened / total))


@dataclass
class _Site:
    opened: int = 0
    row: int = 0  # неудач подряд
    last: float = 0.0
    why: str = ""
    app: str = ""
    strategies: Counter = field(default_factory=Counter)
    ms: deque = field(default_factory=lambda: deque(maxlen=9))


def _median(values) -> int:
    ordered = sorted(values)
    return int(ordered[len(ordered) // 2]) if ordered else 0


class SessionStats:
    def __init__(self, *, clock: Callable[[], float] | None = None) -> None:
        self._clock = clock or (lambda: time.time())
        self._lock = threading.Lock()
        self._started = self._clock()
        self._opened = self._failed = 0
        self._bars: dict[int, list[int]] = {}
        self._ms: deque[float] = deque(maxlen=400)
        self._sites: dict[str, _Site] = {}

    def add(self, event: dict) -> None:
        kind, host = str(event.get("ev") or ""), str(event.get("host") or "").removesuffix("#6")
        if kind not in ("success", "fail", "late") or not host or "/" in host or str(event.get("pool") or "") not in NAMED_POOLS:
            return
        now = self._clock()
        with self._lock:
            site = self._sites.get(host)
            if site is None:
                if len(self._sites) >= MAX_SITES:
                    return
                site = self._sites[host] = _Site()
            site.last = now
            site.app = str(event.get("app") or "") or site.app
            bar = self._bars.setdefault(int(now // BAR_S), [0, 0])
            if kind == "success":
                self._opened += 1
                bar[0] += 1
                site.opened += 1
                site.row = 0
                site.strategies[str(event.get("strategy") or "")] += 1
                ms = float(event.get("ttfb") or 0)
                if ms > 0:
                    self._ms.append(ms)
                    site.ms.append(ms)
            elif kind == "fail":
                self._failed += 1
                bar[1] += 1
                site.row += 1
                site.why = str(event.get("why") or "")
            else:  # сервер ответил после вердикта: неудача снята
                self._failed = max(0, self._failed - 1)
                bar[1] = max(0, bar[1] - 1)
                site.row = max(0, site.row - 1)
            if len(self._bars) > HOUR_BARS * 2:
                for key in sorted(self._bars)[:-HOUR_BARS]:
                    del self._bars[key]

    def view(self, *, limit: int = 5) -> SessionView:
        now = self._clock()
        with self._lock:
            last = int(now // BAR_S)
            bars = tuple(Bar(key * BAR_S, *self._bars.get(key, (0, 0))) for key in range(last - HOUR_BARS + 1, last + 1))
            opened = [(host, site) for host, site in self._sites.items() if site.opened]
            best = sorted(opened, key=lambda item: -item[1].opened)[:limit]
            bad = sorted(((host, site) for host, site in self._sites.items() if site.row >= 2 and now - site.last <= TROUBLE_S),
                         key=lambda item: (item[1].opened > 0, -item[1].row))[:limit]
            return SessionView(
                opened=self._opened, failed=self._failed, sites=len(opened),
                bypassed=sum(1 for _host, site in opened if not _main(site).startswith("pass")),
                answer_ms=_median(self._ms), seconds=int(max(0.0, now - self._started)), bars=bars,
                favourites=tuple(_line(host, site, site.opened) for host, site in best),
                troubled=tuple(_line(host, site, site.row) for host, site in bad),
            )


_SHORT = {
    "обрыв по объёму": "обрывают ответ", "замедление": "замедляют", "запрос не доходит (по имени)": "режут по имени",
    "тишина после запроса": "молчит", "сброс соединения": "сбрасывают", "подмена ответа TLS": "подмена ответа",
    "UDP/QUIC режут": "режут QUIC", "стратегия ломает соединение": "мешает стратегия",
    "стратегия с данными в SYN ломает соединение": "мешает стратегия", "адрес закрыт (по IP)": "адрес закрыт",
    "заглушка провайдера вместо сайта (http)": "заглушка", "сервер сразу закрывает соединение": "сервер отказал",
}


def _main(site: _Site) -> str:
    return site.strategies.most_common(1)[0][0] if site.strategies else ""


def _line(host: str, site: _Site, count: int) -> SiteLine:
    from orchestra.block_picture import KINDS

    why = KINDS.get(site.why, "не отвечает")
    return SiteLine(host=host, count=count, ms=_median(site.ms), bypass=not _main(site).startswith("pass"), app=site.app.removesuffix(".exe"),
                    why=why, short=_SHORT.get(why, "не отвечает"))
