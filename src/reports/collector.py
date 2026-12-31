"""Сбор событий в компактные строки отчёта.

Итоги подбора движка складываются за 10 минут по ключу (сайт, подсеть адреса, пул, стратегия, итог, причина,
программа): тысяча соединений к одному сайту — одна строка со счётчиком. Ошибки складываются по подписи
(тип + места в коде) и уходят сразу, не дожидаясь конца окна.
"""

from __future__ import annotations

import ipaddress
import random
import re
import statistics
import threading
import time
from collections import Counter

from reports.issues import IssueBook, pattern_of

WINDOW_S = 600
STUCK_HOSTS = 5
STUCK_FAILS = 3
_RESULTS = {"success": "ok", "fail": "fail", "late": "late"}


def subnet_of(ip: str) -> str:
    try:
        addr = ipaddress.ip_address(str(ip or "").strip().strip("[]"))
    except ValueError:
        return ""
    prefix = 24 if addr.version == 4 else 48
    return str(ipaddress.ip_network(f"{addr}/{prefix}", strict=False))


def _note_facts(facts: dict, event: dict, offset: float) -> None:
    """Подробности строки, без которых о сбое приходилось гадать (ZAP-0488 2026-12-22, «5000 мс» в Discord и перебор на видео):

    at / last — на какой секунде окна это случилось впервые и в последний раз (раньше порядок событий внутри десяти минут
    был не виден); kb — больше всего пришло от сервера; ping, lost — худший пинг звонка и сколько пингов осталось без ответа;
    wait — дольше всего ждали ответа на запрос, мс; sent — повторов без ответа; held — сколько сервер держал запрос и всё же
    ответил, мс; again — повторов запроса, на который ответа не было (0 не пишется: запрос дошёл); said_* — сколько раз
    сервер на вопрос движка ответил, что думает сам (held), что его ответ потерялся (lost), что запрос не дошёл (unheard),
    и сколько раз его ответа не было видно (none)."""
    def number(name: str) -> float:
        try:
            return float(event.get(name) or 0)
        except (TypeError, ValueError):
            return 0.0

    second = max(0, int(offset))
    facts.setdefault("at", second)
    if second > facts["at"]:
        facts["last"] = second
    lost = number("pings") - number("pongs")
    for name, value in (("kb", number("in") / 1024), ("ping", number("ping")), ("lost", lost), ("wait", number("wait")), ("sent", number("resent")),
                        ("held", number("held")), ("again", number("ask_resent"))):
        if value >= 1 and value > facts.get(name, 0):
            facts[name] = int(value)
    if number("asked") >= 1:
        said = str(event.get("said") or "none")
        name = "said_" + (said if said in ("held", "lost", "unheard") else "none")
        facts[name] = facts.get(name, 0) + 1
    # почему молчащего сервера ждали дольше: других соединений не было (alone) или его не спросили (unasked_left — программа
    # сама закрыла свою сторону). Отчёты 27.12.2026: половина зависших видео ждала 21 с, и по строке было не понять почему
    if number("alone") >= 1:
        facts["alone"] = facts.get("alone", 0) + 1
    unasked = str(event.get("unasked") or "")
    if unasked in ("left", "no_packet", "late"):
        facts["unasked_" + unasked] = facts.get("unasked_" + unasked, 0) + 1


class Collector:
    def __init__(self, *, clock=time.time, window_s: int = WINDOW_S, offset: float | None = None) -> None:
        self._clock = clock
        self._window = window_s
        # своё смещение окон у каждой установки: 50 тысяч программ не приходят на сервер в одну секунду
        self._offset = random.uniform(0, window_s) if offset is None else offset
        self._lock = threading.Lock()
        self._rollup: dict[tuple, list] = {}  # ключ -> [сколько, времена ответа, подробности]
        self._issues = IssueBook(clock=clock)
        self._plain: list[dict] = []
        self._fails: dict[str, list[float]] = {}
        self._oks: dict[str, float] = {}
        self._features: dict[tuple, list] = {}

    def _window_start(self, ts: float) -> float:
        return ((ts - self._offset) // self._window) * self._window + self._offset

    # ------------------------------------------------------------------------------------------------------------
    def add_engine_event(self, event: dict) -> None:
        result = _RESULTS.get(str(event.get("ev") or ""))
        if result is None:
            return
        host = str(event.get("host") or "").strip().lower()
        strategy = str(event.get("strategy") or "")
        if not host or not strategy:
            return
        now = self._clock()
        key = (
            self._window_start(now), host, subnet_of(event.get("ip")), str(event.get("pool") or ""), strategy, result,
            str(event.get("why") or "") if result != "ok" else "", str(event.get("app") or "").lower()[:60],
        )
        try:
            ms = float(event.get("ttfb") or 0)
        except (TypeError, ValueError):
            ms = 0.0
        with self._lock:
            slot = self._rollup.setdefault(key, [0, [], {}])
            slot[0] += 1
            if ms > 0 and len(slot[1]) < 50:
                slot[1].append(ms)
            _note_facts(slot[2], event, now - key[0])
            if result == "ok":
                self._oks[host] = now
            elif result == "late":
                # сервер ответил после вердикта: это снятая неудача, а не ещё одна
                if self._fails.get(host):
                    self._fails[host].pop()
            elif "/" not in host:
                # адреса без имени («83.94.71.0/24») — собеседники торрентов и VPN: их молчание не значит, что сайты не
                # открываются (автоотчёты 2026-12-22: 18 из 29 журналов «ничего не находит» были о них)
                self._fails.setdefault(host, []).append(now)

    def add_error(self, kind: str, message: str, frames: list[str], *, warning: bool = False) -> bool:
        """True — в этом запуске такого ещё не было (отправить сразу)."""
        from log.problem_types import classify_report

        rows, kind = [str(f)[:160] for f in frames[-12:]], str(kind or "error")[:80]
        problem = classify_report(kind, str(message or ""), rows, warning)
        with self._lock:
            return self._issues.add("warning" if warning else "error", kind, str(message or ""), rows, problem)

    def add_log_error(self, level: str, message: str, place: str = "") -> bool:
        """Строка журнала WARNING/ERROR/CRITICAL: подпись — место в коде и текст без имён, адресов и чисел."""
        full = str(message or "")
        text = full.split("\n", 1)[0][:300]
        frames = ([place] if place else []) + [pattern_of(text)]
        if "Traceback (most recent call last)" in full:
            # запись с исключением (asyncio «Exception in callback …» и т. п.): без последней строки стека не видно,
            # что случилось. Автоотчёты 2026-12-21: 431 раз «…_call_connection_lost()» у одного человека — и ни слова
            # о самой ошибке
            last = [line.strip() for line in full.splitlines() if line.strip()][-1][:200]
            text = f"{text} → {last}"
            frames += frames_of_text(full) + [pattern_of(last)]
        return self.add_error(f"log.{level.lower()}", text, frames, warning=level.lower() == "warning")

    def add_feature(self, area: str, name: str, result: str, fields: dict, ms: float = 0.0, *, times: int = 1) -> None:
        """Событие любой части программы (пресеты, hosts, DNS …): одинаковые за окно — одна строка со счётчиком."""
        now = self._clock()
        key = (self._window_start(now), str(area), str(name), str(result),
               tuple(sorted((str(k), v) for k, v in (fields or {}).items())))
        with self._lock:
            if key not in self._features and len(self._features) >= 400:
                return  # предел строк за окно: шумная часть программы не вытесняет остальное
            slot = self._features.setdefault(key, [0, []])
            slot[0] += max(1, int(times))
            if ms and ms > 0 and len(slot[1]) < 50:
                slot[1].append(float(ms))

    def add(self, event: dict) -> None:
        """Событие, которое не складывается (итог BlockCheck, закрытый адрес, начало работы)."""
        with self._lock:
            if len(self._plain) < 500:
                self._plain.append(dict(event))

    # ------------------------------------------------------------------------------------------------------------
    def take(self, *, force: bool = False) -> list[dict]:
        """Готовые строки: окна, которые закрылись (все — при выходе), ошибки и простые события."""
        now = self._clock()
        out: list[dict] = []
        with self._lock:
            for key in [k for k in self._rollup if force or k[0] + self._window <= now]:
                count, times, facts = self._rollup.pop(key)
                start, host, subnet, pool, strategy, result, why, app = key
                row = {"kind": "verdict", "t": int(start), "host": host, "subnet": subnet, "proto": pool,
                       "strategy": strategy, "result": result, "count": count}
                if why:
                    row["why"] = why
                if app:
                    row["app"] = app
                if times:
                    row["ms"] = int(statistics.median(times))
                row.update(facts)
                out.append(row)
            for key in [k for k in self._features if force or k[0] + self._window <= now]:
                count, times = self._features.pop(key)
                start, area, name, result, fields = key
                row = {"kind": "feature", "t": int(start), "area": area, "name": name, "result": result, "count": count}
                if fields:
                    row["fields"] = dict(fields)
                if times:
                    row["ms"] = int(statistics.median(times))
                out.append(row)
            out.extend(self._issues.take(force=force))
            out.extend(self._plain)
            self._plain.clear()
        return out

    def has_errors(self) -> bool:
        with self._lock:
            return self._issues.pending()

    def stuck_hosts(self, limit: int = 8) -> list[str]:
        """Сайты, на которых за окно были только неудачи (для сводки журнала «оркестратор ничего не находит»)."""
        now = self._clock()
        with self._lock:
            rows = [(len([t for t in times if now - t < self._window]), host) for host, times in self._fails.items()
                    if now - self._oks.get(host, -1e18) >= self._window]
        return [host for n, host in sorted(rows, reverse=True) if n >= STUCK_FAILS][:limit]

    def stuck(self) -> bool:
        """Оркестратор ничего не находит: за 10 минут у пяти сайтов только неудачи (по три и больше)."""
        now = self._clock()
        with self._lock:
            bad = 0
            for host in list(self._fails):
                times = [t for t in self._fails[host] if now - t < self._window]
                if not times:
                    del self._fails[host]
                    continue
                self._fails[host] = times
                if len(times) >= STUCK_FAILS and now - self._oks.get(host, -1e18) >= self._window:
                    bad += 1
            return bad >= STUCK_HOSTS


_TEXT_FRAME = re.compile(r'File "([^"]+)", line (\d+), in (\S+)')


def frames_of_text(stack: str, limit: int = 6) -> list[str]:
    """Места в коде программы из текста стека («модуль.функция:строка»), самые глубокие последними; без стандартной
    библиотеки и чужих пакетов — так одинаковые зависания у разных людей сходятся в одну группу."""
    frames = []
    for path, line, func in _TEXT_FRAME.findall(str(stack or "")):
        name = path.replace("\\", "/")
        lower = name.lower()
        if "site-packages" in lower or "<frozen" in lower or "/lib/python" in lower:
            continue
        parts = [p for p in name.split("/") if p]
        tail = parts[-2:] if len(parts) >= 2 else parts
        module = "/".join(tail).removesuffix(".py")
        if "_internal" in lower or "_inter~" in lower:
            inside = re.split(r"(?i)/_inter(?:nal|~\d)/", name, maxsplit=1)
            module = inside[-1].removesuffix(".py") if len(inside) > 1 else module
        if module in {"threading", "queue", "selectors", "socket", "ssl", "subprocess", "enum"}:
            continue
        frames.append(f"{module}.{func}:{line}")
    return frames[-limit:]


def frames_of(tb) -> list[str]:
    """Места в коде программы (без чужих библиотек и без путей): «модуль.функция:строка»."""
    import traceback

    frames = []
    for entry in traceback.extract_tb(tb):
        name = entry.filename.replace("\\", "/")
        if "site-packages" in name or "/lib/python" in name.lower():
            continue
        module = name.rsplit("/", 1)[-1].removesuffix(".py")
        frames.append(f"{module}.{entry.name}:{entry.lineno}")
    return frames


def most_common(values: list[str]) -> str:
    return Counter(values).most_common(1)[0][0] if values else ""
