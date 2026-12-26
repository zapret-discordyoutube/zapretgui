"""Картина блокировок по сайтам: как именно провайдер мешает каждому сайту и что оркестратор успел с этим сделать.

Владелец 2026-12-19: «блокируют по-разному, нужно чтобы программа всё это понимала» и «улучши логи, чтобы понять, как
работало». Журнал пишет события по одному; эта сводка собирает их по сайту: сколько удач и неудач, какими способами
сайт блокируют (по объёму, по имени, по адресу, сбросом, подменой DNS…), сколько стратегий перепробовано, какая
сработала и кто сайт открывал. Раз в пять минут в журнал запуска идёт сводка по сайтам с бедой, при остановке — итог.
Чистые функции: без Qt и ввода-вывода.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

from orchestra.control import POOL_TITLES
from orchestra.native_events import site_label

__all__ = ["KINDS", "SitePicture", "pictures", "summary_lines"]

# why события -> вид блокировки (одно слово-понятие на вид)
KINDS = {
    "cut": "обрыв по объёму",
    "stalled": "обрыв по объёму",
    "cut_late": "обрыв по объёму",
    "stalled_late": "обрыв по объёму",
    "throttled": "замедление",
    "retrans": "запрос не доходит (по имени)",
    "no_answer": "запрос не доходит (по имени)",
    "silent": "тишина после запроса",
    "rst": "сброс соединения",
    "alert": "подмена ответа TLS",
    "udp_no_answer": "UDP/QUIC режут",
    "udp_cut": "UDP режут после первых пакетов",
    "quic_stuck": "UDP/QUIC режут",
    "client_alert": "стратегия ломает соединение",
    "client_alert_late": "стратегия ломает соединение",
    "fake_reached": "стратегия ломает соединение",
    "unheard": "стратегия ломает соединение",
    "dpi_redirect": "заглушка провайдера вместо сайта (http)",
    "closed_early": "сервер сразу закрывает соединение",
    "syn_broken": "стратегия с данными в SYN ломает соединение",
    "udp_stalled_late": "звонок обрывается посреди разговора",
    "voice_cut": "звонок замолкает после первых пакетов",
    "voice_lost": "звонок обрывается посреди разговора",
    "chat_cut": "служебный канал звонка замолкает",
    "chat_late": "служебный канал звонка замолкает",
    "addr_down": "адрес закрыт (по IP)",
    "gave_up": "браузер не дождался",
}
# the engine opened the site without bypass and the browser refused it too (event browser_refuses): the refusals before
# that check were the certificate as well, not a broken strategy (tbank.ru on win10, 22.0.1.90)
_REFUSED_KIND = "браузер не доверяет сертификату сайта"
# что с видом делать: подсказка для человека и для разбора журнала
ADVICE = {
    "обрыв по объёму": "нужны стратегии, которые проносят большие ответы",
    "замедление": "нужны стратегии против замедления",
    "запрос не доходит (по имени)": "провайдер узнаёт имя сайта: нужна стратегия, которая прячет имя",
    "тишина после запроса": "имя сайта или адрес под блокировкой",
    "сброс соединения": "провайдер сбрасывает соединение по имени",
    "подмена ответа TLS": "провайдер подменяет ответ",
    "UDP/QUIC режут": "браузер уйдёт на TCP, это нормально",
    "UDP не отвечает": "провайдер режет эти пакеты целиком: нужна другая стратегия",
    "звонок замолкает после первых пакетов": "нужна другая стратегия: Discord пробует снова раз в минуту, оркестратор её сменит",
    "служебный канал звонка замолкает": "в звонке никого не слышно и Discord переподключается: нужна другая стратегия, оркестратор её сменит",
    "стратегия ломает соединение": "фейк стратегии доходит до сервера: она не подходит",
    "адрес закрыт (по IP)": "обход не поможет, нужен другой адрес",
    "подмена DNS": "ответ DNS подменяют, программа его отбрасывает",
    "заглушка провайдера вместо сайта (http)": "провайдер узнаёт сайт в http-запросе: нужна стратегия, которая прячет имя (или https-ссылка)",
    "сервер сразу закрывает соединение": "стратегия портит запрос: нужна другая",
    _REFUSED_KIND: "без обхода то же самое: стратегии ни при чём, менять их незачем",
}


@dataclass
class SitePicture:
    host: str
    pool: str
    ok: int = 0
    fail: int = 0
    kinds: Counter = field(default_factory=Counter)
    tried: set = field(default_factory=set)
    worked: Counter = field(default_factory=Counter)
    apps: Counter = field(default_factory=Counter)
    names: Counter = field(default_factory=Counter)
    locked: str = ""
    alerts: int = 0  # «браузер отверг ответ» among the failures
    refused: bool = False
    slow: int = 0  # поздние ответы: снятые неудачи и ожидания, про которые сервер сам сказал, что думает
    own: int = 0  # из них медлил сам сайт (так ответил его сервер, движок: ask_server)
    failed: dict[str, list[str]] = field(default_factory=dict)  # стратегия -> виды её неудач, последняя в конце

    @property
    def main_kind(self) -> str:
        return self.kinds.most_common(1)[0][0] if self.kinds else ""


def pictures(events, *, since: float = 0.0) -> list[SitePicture]:
    """Сводка по (сайт, протокол) из событий начиная с since (unix-время)."""
    found: dict[tuple[str, str], SitePicture] = {}
    for event in events:
        try:
            if float(event.get("t") or 0) < since:
                continue
        except (TypeError, ValueError):
            continue
        kind, host, pool = str(event.get("ev") or ""), str(event.get("host") or ""), str(event.get("pool") or "")
        if kind not in ("success", "fail", "addr_fallback", "unreach", "dns_forged", "lock", "late", "browser_refuses") or not host:
            continue
        site = found.setdefault((host, pool), SitePicture(host, pool))
        strategy = str(event.get("strategy") or "")
        if event.get("app"):
            site.apps[str(event["app"])] += 1
        if event.get("sni"):
            site.names[str(event["sni"])] += 1
        if kind == "success":
            site.ok += 1
            site.tried.add(strategy)
            site.worked[strategy] += 1
            if event.get("said") == "held" and float(event.get("held") or 0) >= 4000:
                site.slow += 1
                site.own += 1
        elif kind == "fail":
            site.fail += 1
            site.tried.add(strategy)
            why = str(event.get("why") or "")
            site.alerts += why == "client_alert"
            # «браузер уйдёт на TCP» верно только для QUIC: у звонка или игры другого пути нет
            name = "UDP не отвечает" if why == "udp_no_answer" and pool != "quic" else KINDS.get(why, "другое")
            site.kinds[name] += 1
            site.failed.setdefault(strategy, []).append(name)
        elif kind == "late":
            # the server answered after the «no answer» verdict: that failure is taken back (a slow server, not a block)
            site.fail = max(0, site.fail - 1)
            # вместе с её видом: discord.com в отчёте 22.0.1.98 получал «обрыв по объёму, ни одна не сработала», хотя
            # сервер каждый раз отвечал, просто через 10 секунд
            if site.failed.get(strategy):
                site.kinds[site.failed[strategy].pop()] -= 1
                site.kinds = +site.kinds
            site.slow += 1
            site.own += event.get("said") == "held"
        elif kind == "unreach":
            site.kinds["адрес не принимает соединение"] += 1
        elif kind == "addr_fallback" and event.get("probe"):
            # вывод пробы по уровням, а не «молчит на много стратегий» (addr_blocked — ещё не вывод)
            verdict = str(event.get("probe"))
            label = {"ip_banned": "адрес закрыт (по IP)", "tls_silent": "TLS к адресу режут целиком",
                     "sni_block": "режут имя сайта (адрес открыт)"}.get(verdict)
            if label:
                site.kinds[label] += 1
        elif kind == "dns_forged":
            site.kinds["подмена DNS"] += 1
        elif kind == "lock":
            site.locked = strategy
        elif kind == "browser_refuses":
            site.refused = True
    for site in found.values():
        if site.refused and not site.ok:
            site.kinds[KINDS["client_alert"]] -= site.alerts
            site.kinds[_REFUSED_KIND] += max(1, site.alerts)
            site.kinds = +site.kinds
    return list(found.values())


def _own(site: SitePicture) -> str:
    return f", из них медлил сам сайт: {site.own}" if site.own else ""


def _line(site: SitePicture) -> str:
    title = POOL_TITLES.get(site.pool, site.pool.upper())
    parts = [f"{site.ok}✓/{site.fail}✗"]
    if site.kinds:
        parts.append("блокировка: " + ", ".join(f"{kind} ×{n}" for kind, n in site.kinds.most_common(3)))
    if site.slow:
        parts.append(f"поздних ответов: {site.slow}{_own(site)} (неудачами не считаются)")
    if site.tried:
        parts.append(f"перепробовано стратегий: {len(site.tried)}")
    if site.locked:
        parts.append(f"закреплена {site.locked}")
    elif site.worked:
        best, n = site.worked.most_common(1)[0]
        parts.append(f"сработала {best} ×{n}")
    else:
        parts.append("ни одна не сработала")
    advice = ADVICE.get(site.main_kind, "")
    if advice and not site.worked:
        parts.append(advice)
    if site.names:
        parts.append("имена: " + ", ".join(name for name, _n in site.names.most_common(3)))
    if site.apps:
        parts.append("программы: " + ", ".join(app for app, _n in site.apps.most_common(3)))
    return f"{site_label(site.host)} [{title}] — " + " · ".join(parts)


def _nameless(found: list[SitePicture], limit: int = 4) -> list[str]:
    """Адреса без имени по программам: «qbittorrent.exe: адресов без имени 120, отвечали 31, молчали 89»."""
    per: dict[str, list[int]] = {}
    for site in found:
        if "/" in site.host:
            app = site.apps.most_common(1)[0][0] if site.apps else "программа не узнана"
            row = per.setdefault(app, [0, 0])
            row[0 if site.ok else 1] += 1
    rows = sorted(per.items(), key=lambda item: -sum(item[1]))[:limit]
    return [f"{app}: адресов без имени {good + bad}, отвечали {good}, молчали {bad}" for app, (good, bad) in rows]


def summary_lines(events, *, since: float = 0.0, title: str = "КАРТИНА", limit: int = 15, now: float | None = None, quiet: Counter | None = None) -> list[str]:
    """Строки сводки для журнала: сайты с бедой (неудачи без удач — первыми), не больше limit. quiet — повторные удачи,
    которым отдельной строки не дали (владелец 2026-12-26: «почему в логах иногда не попадают сайты?»)."""
    found = pictures(events, since=since)
    # адреса без имени (участники раздач, игроки, узлы VPN) — одной строкой на программу: у торрента их сотни, и они
    # вытесняли из сводки настоящие сайты (автоотчёты 2026-12-22)
    sites = [site for site in found if "/" not in site.host and (site.fail >= 2 or (site.kinds and not site.ok))]
    stamp = datetime.fromtimestamp(now).strftime("%H:%M:%S") if now else datetime.now().strftime("%H:%M:%S")
    ok, fail = sum(site.ok for site in found), sum(site.fail for site in found)
    slow = sorted((site for site in found if site.slow and site not in sites), key=lambda s: -s.slow)
    if ok + fail == 0 and not sites and not slow:
        return []
    lines = [f"[{stamp}] 📊 {title}: соединений с итогом {ok + fail}, удач {ok} ({round(100 * ok / max(1, ok + fail))} %), "
             f"сайтов {sum('/' not in site.host for site in found)}"]
    lines += [f"[{stamp}] 📊   {text}" for text in _nameless(found)]
    if quiet:
        shown = ", ".join(f"{site_label(host)} ×{n}" for host, n in quiet.most_common(12))
        rest = len(quiet) - 12
        lines.append(f"[{stamp}] 📊   открылись как раньше, отдельной строки нет: {shown}{f' и ещё сайтов: {rest}' if rest > 0 else ''}")
    if slow:
        names = ", ".join(f"{site_label(site.host)} ×{site.slow}{_own(site)}" for site in slow[:6])
        lines.append(f"[{stamp}] 📊   отвечают поздно, но не закрыты: {names}")
    if not sites:
        return lines
    sites.sort(key=lambda s: (s.ok > 0, -(s.fail - s.ok), s.host))
    lines += [f"[{stamp}] 📋 {title}: сайты с блокировкой — {len(sites)}" + (f", показаны {limit}" if len(sites) > limit else "")]
    lines += [f"[{stamp}] 📋   {_line(site)}" for site in sites[:limit]]
    return lines


def _median(values: list[float]) -> float:
    values = sorted(values)
    n = len(values)
    return 0.0 if not n else (values[n // 2] if n % 2 else (values[n // 2 - 1] + values[n // 2]) / 2)


def speed_lines(events, *, since: float = 0.0, title: str = "СКОРОСТЬ", limit: int = 12, now: float | None = None) -> list[str]:
    """How fast each strategy opened a site (owner 2026-12-19: «открывать максимально быстро»): sites where two or
    more strategies worked in the window, the fastest first; and every move of a lock to a faster strategy."""
    from orchestra.native_events import ms_text, speed_text

    per: dict[tuple[str, str], dict[str, tuple[list[float], list[float]]]] = {}
    moves: list[str] = []
    for event in events:
        try:
            if float(event.get("t") or 0) < since:
                continue
        except (TypeError, ValueError):
            continue
        kind, host, pool = str(event.get("ev") or ""), str(event.get("host") or ""), str(event.get("pool") or "")
        if kind == "faster" and host:
            title_pool = POOL_TITLES.get(pool, pool.upper())
            from orchestra.native_events import faster_text

            moves.append(f"{site_label(host)} [{title_pool}] — {event.get('strategy')} вместо {event.get('from')}: {faster_text(event)}")
            continue
        if kind != "success" or not host or "/" in host:
            continue
        ttfb, kbs = float(event.get("ttfb") or 0), float(event.get("kbs") or 0)
        if ttfb <= 0:
            continue
        # a download speed only over a big answer (as the engine learns it, 48 KB+): a small one says nothing
        # about the path (gstatic.com «4 КБ/с» on 1 KB answers in the owner's log 2026-12-19)
        if float(event.get("in") or 0) < 48 * 1024:
            kbs = 0.0
        lat, rate = per.setdefault((host, pool), {}).setdefault(str(event.get("strategy") or ""), ([], []))
        lat.append(ttfb)
        if kbs > 0:
            rate.append(kbs)
    rows = []
    for (host, pool), strategies in per.items():
        if len(strategies) < 2:
            continue
        ranked = sorted(strategies.items(), key=lambda item: _median(item[1][0]))
        best = _median(ranked[0][1][0])
        worst = _median(ranked[-1][1][0])
        parts = []
        for strategy, (lat, rate) in ranked[:4]:
            text = f"{strategy}: ответ {ms_text(_median(lat))} ×{len(lat)}"
            if rate:
                text += f", загрузка {speed_text(_median(rate))}"
            parts.append(text)
        rows.append((worst / best if best else 1.0, f"{site_label(host)} [{POOL_TITLES.get(pool, pool.upper())}] — быстрее всех " + "; ".join(parts)))
    if not rows and not moves:
        return []
    rows.sort(key=lambda row: -row[0])
    stamp = datetime.fromtimestamp(now).strftime("%H:%M:%S") if now else datetime.now().strftime("%H:%M:%S")
    lines = [f"[{stamp}] ⚡ {title}: сайты, где сработали разные стратегии — {len(rows)}" + (f", показаны {limit}" if len(rows) > limit else "")]
    lines += [f"[{stamp}] ⚡   {text}" for _ratio, text in rows[:limit]]
    lines += [f"[{stamp}] ⚡   закрепление перешло на более быструю: {text}" for text in moves[:limit]]
    return lines
