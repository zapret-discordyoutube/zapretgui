"""Проблема у провайдера, а не в обходе: молчат сайты, которым обход не нужен.

Отчёты 26.12.2026: у провайдера AS35815 с 17:30 терялось 82 % соединений, без обхода столько же, сколько с ним. Человек
видел только «ничего не открывается» и винил Zapret (владелец: «было бы очень полезно, чтобы пользователь знал, что
провайдер чудит»).

Свидетели — сайты, которые на этом компьютере уже открывались без обхода (стратегия «pass») хотя бы трижды и почти без
неудач. Программа ничего не проверяет сама: хватает соединений, которые открывает человек. Плохо, когда за WINDOW_S:

* молчат свидетели хотя бы в NETWORKS разных сетях, и их не меньше SHARE от всех ответивших и промолчавших;
* среди молчащих есть обычный российский сайт (VK, Яндекс: сети lists/ipset-ru-white.txt): зарубежные серверы, особенно
  малоизвестные, замолкают и сами по себе;
* среди всех соединений, с обходом и без, неудач не меньше, чем удач;
* так продолжается HOLD_S: минутный сбой никому не интересен.

Та же проверка на отчётах 1266 человек за двое с половиной суток: около дюжины срабатываний, и каждый раз не открывались
VK, Яндекс или другие обычные сайты. Сменой фильтра это быть не может: она не трогает сайты, которые открываются без обхода.

Конец — свидетели снова отвечают CALM_S подряд. Событий два: «provider_down» и «provider_up»; их пишет в ленту и журнал
orchestra_runner, а уведомление показывает main.post_startup_provider.
"""

from __future__ import annotations

import re
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable

__all__ = ["ProviderWatch", "log_line", "on_change", "proven_from", "tell", "words"]

WINDOW_S = 180.0
HOLD_S = 120.0
CALM_S = 120.0
NETWORKS = 3
SHARE = 0.6
PROVEN = 3
FORGET_S = 1800.0  # свидетелей давно не слышно: чем кончилось, неизвестно
SILENT = frozenset({"silent", "retrans", "cut", "stalled", "no_answer"})
KINDS = ("provider_down", "provider_up")
_PASS = re.compile(r"pass(?:_[0-9a-f]{4})?\Z")  # в наборах без каталога у «без обхода» имя с хвостом


def _network(ip: str) -> str:
    text = str(ip or "").strip("[] ")
    if ":" in text:
        return ":".join(text.split(":")[:3])
    return text.rpartition(".")[0]


def proven_from(rows: Iterable[tuple]) -> dict[str, list[float]]:
    """Из базы оркестратора (host, id, ok, fail): какие сайты открывались без обхода раньше, до этого запуска."""
    found: dict[str, list[float]] = {}
    for host, strategy, ok, fail in rows:
        if _PASS.match(str(strategy or "")):
            entry = found.setdefault(str(host), [0.0, 0.0])
            entry[0] += float(ok or 0)
            entry[1] += float(fail or 0)
    return found


class ProviderWatch:
    """Одна на запуск оркестратора. ``note`` зовётся из потока событий движка: только память, ничего не ждёт."""

    def __init__(self, proven: dict[str, list[float]] | None = None, *, is_home: Callable[[str], bool], clock: Callable[[], float] | None = None) -> None:
        self._clock = clock or (lambda: time.time())
        self._is_home = is_home
        self._proven = {host: list(counts) for host, counts in (proven or {}).items()}
        self._seen: deque[tuple[float, str, str, bool, bool]] = deque()  # время, сайт, сеть, ответил ли, российский ли
        self._all: deque[tuple[float, bool]] = deque(maxlen=4000)
        self._bad_since = self._bad_last = self._calm_since = 0.0
        self.opened_at = 0.0  # когда последний раз что-нибудь открылось без обхода
        self.down_since = 0.0  # с какого времени плохо; 0 — всё хорошо или ещё не ясно

    def note(self, event: dict) -> dict | None:
        """Событие движка; ответ — новое событие, если состояние сменилось."""
        kind = str(event.get("ev") or "")
        now = self._clock()
        if kind == "line_down" or (kind == "line_up" and int(event.get("n") or 0) >= NETWORKS):
            # движок сам увидел, что линия стоит: пока это так, неудачи он придерживает и о них не сообщает
            for number in range(min(8, int(event.get("n") or 0))):
                self._seen.append((now, "", f"line-{number}", False, False))
        elif kind in ("success", "fail") and str(event.get("pool") or "") == "tls":
            self._note_connection(event, kind == "success", now)
        else:
            return None
        return self._judge(now)

    def _note_connection(self, event: dict, opened: bool, now: float) -> None:
        self._all.append((now, opened))
        if not _PASS.match(str(event.get("strategy") or "")):
            return
        host = str(event.get("host") or "")
        counts = self._proven.setdefault(host, [0.0, 0.0])
        if counts[0] >= PROVEN and counts[1] * 4 <= counts[0] and (opened or str(event.get("why") or "") in SILENT):
            ip = str(event.get("ip") or "").strip("[] ")
            self._seen.append((now, str(event.get("sni") or host), _network(ip) or host, opened, bool(ip) and self._is_home(ip)))
        if opened:
            counts[0] += 1
            self.opened_at = now
        elif not self._bad_since:  # пока плохо всем, свидетель не перестаёт быть свидетелем
            counts[1] += 1

    def _networks(self, now: float) -> tuple[set[str], set[str]]:
        while self._seen and now - self._seen[0][0] > WINDOW_S:
            self._seen.popleft()
        last = {network: opened for _t, _host, network, opened, _home in self._seen}
        return {name for name, opened in last.items() if not opened}, {name for name, opened in last.items() if opened}

    def _most_fail(self, now: float) -> bool:
        while self._all and now - self._all[0][0] > WINDOW_S:
            self._all.popleft()
        return 2 * sum(1 for _t, opened in self._all if not opened) >= len(self._all)

    def _judge(self, now: float) -> dict | None:
        silent, answering = self._networks(now)
        if self._bad_since and now - self._bad_last > FORGET_S:
            self._bad_since = 0.0
            if self.down_since:
                return self._event("provider_up", now, forgotten=True)
        if len(silent) >= NETWORKS and len(silent) >= SHARE * (len(silent) + len(answering)):
            self._calm_since, self._bad_last = 0.0, now
            self._bad_since = self._bad_since or now
            if not self.down_since and now - self._bad_since >= HOLD_S and self._most_fail(now) and self._home_is_silent(silent):
                self.down_since = self._bad_since
                return self._event("provider_down", now, sites=self._silent_sites(), n=len(silent))
        elif self._bad_since and len(answering) >= 2 and len(answering) > len(silent):
            self._calm_since = self._calm_since or now
            if not self.down_since or now - self._calm_since >= CALM_S:
                was_down = self.down_since
                self._bad_since = self._calm_since = 0.0
                if was_down:
                    return self._event("provider_up", now)
        else:
            self._calm_since = 0.0
        return None

    def _home_is_silent(self, silent: set[str]) -> bool:
        return any(home and network in silent for _t, _host, network, _opened, home in self._seen)

    def _silent_sites(self) -> list[str]:
        """Российские первыми: их человек знает и может открыть сам."""
        names = [(not home, host.removesuffix("#6")) for _t, host, _n, opened, home in reversed(self._seen) if host and "/" not in host and not opened]
        return [host for _foreign, host in sorted(dict.fromkeys(names), key=lambda item: item[0])][:3]

    def _event(self, kind: str, now: float, *, sites: Iterable[str] = (), n: int = 0, forgotten: bool = False) -> dict:
        since = self.down_since or now
        if kind == "provider_up":
            self.down_since = 0.0
        return {"t": now, "ev": kind, "pool": "tls", "host": "провайдер", "strategy": "", "ok": 0, "fail": 0, "n": n,
                "sec": int(now - since), "since": since, "sites": list(sites), "forgotten": forgotten}


def words(event: dict) -> str:
    minutes = max(1, round(int(event.get("sec") or 0) / 60))
    if event.get("ev") == "provider_up":
        if event.get("forgotten"):
            return "сайтов без обхода давно никто не открывал: чем кончилась проблема у провайдера, неизвестно"
        return f"сайты без обхода снова открываются, проблема у провайдера длилась {minutes} мин"
    sites = ", ".join(event.get("sites") or ())
    return (f"похоже, проблема у провайдера: уже {minutes} мин в {int(event.get('n') or 0)} разных сетях не открываются сайты, "
            f"которым обход не нужен{f' ({sites})' if sites else ''}. Стратегии тут ни при чём")


def log_line(event: dict) -> str:
    stamp = time.strftime("%H:%M:%S", time.localtime(float(event.get("t") or 0)))
    return f"[{stamp}] 📡 PROVIDER: {words(event)}"


# ---- кому сказать (окно узнаёт отсюда, сам оркестратор об уведомлениях не знает)

_lock = threading.Lock()
_listener: Callable[[dict, bool], None] | None = None


def on_change(listener: Callable[[dict, bool], None] | None) -> None:
    """listener(событие, включён ли VPN)."""
    global _listener
    with _lock:
        _listener = listener


def tell(event: dict, *, vpn: bool = False) -> None:
    with _lock:
        listener = _listener
    if listener is not None:
        listener(event, vpn)
