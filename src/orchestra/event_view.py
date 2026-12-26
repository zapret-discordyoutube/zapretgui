"""Строки ленты событий оркестратора для страницы: чистые функции (без Qt и ввода-вывода)."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import datetime

from orchestra.control import POOL_TITLES
from orchestra.provider_watch import words as provider_words
from orchestra.native_events import V6_TAG, block_kind, ping_text, site_name, speed_text, choose_reason, details_text, direct_text, faster_text, hang_text, late_text, short_reason, OWN_SERVER_NOTE, refused_text, site_label, srv_refuses_text, browser_refuses_text, unlock_reason, server_text, storm_text, peers_text, torrent_text, unlock_facts, unreach_text, dns_forged_text, addr_blocked_text, addr_fallback_text, why_text, line_text, portal_text, rest_over_text, rest_text, tunnel_text, part_text, relock_text

# вид события: значок, слово, ключ цвета
_KINDS = {
    "lock": ("🔒", "закреплена", "good"),
    "success": ("✓", "сработала", "good"),
    "fail": ("✗", "не сработала", "bad"),
    "unlock": ("🔓", "закрепление снято", "warn"),
    "dpi_changed": ("⚠", "провайдер сменил блокировку", "warn"),
    "reset": ("↺", "сайт забыт", "muted"),
    "choose": ("→", "пробует", "muted"),
    "unreach": ("⛔", "не принимает соединение", "bad"),
    "dns_forged": ("🛡", "подменённый ответ DNS отброшен", "warn"),
    "addr_blocked": ("⛔", "адрес молчит, проверяется", "warn"),
    "addr_fallback": ("🔀", "другой адрес", "warn"),
    "faster": ("⚡", "быстрее", "good"),
    "late": ("↩", "неудача снята", "good"),
    "syn_broken": ("⚠", "стратегия сломала соединение", "warn"),
    "storm": ("🌊", "поток соединений без ответа", "warn"),
    "torrent": ("🧲", "торрент, без обхода", "muted"),
    "direct": ("🚀", "мимо движка, на полной скорости", "good"),
    "peers": ("👥", "чужие компьютеры молчат, это не сайты", "muted"),
    "server": ("🧭", "свой подбор для сервера", "warn"),
    "refused": ("🚪", "сервер закрыт, взят запасной", "warn"),
    "srv_refuses": ("🙅", "сервер сам отказывает", "warn"),
    "browser_refuses": ("📜", "браузер не принял сертификат", "warn"),
    "line_down": ("📶", "линия стоит", "warn"),
    "line_up": ("📶", "линия отвечает", "good"),
    "provider_down": ("📡", "похоже, проблема у провайдера", "warn"),
    "provider_up": ("📡", "связь у провайдера вернулась", "good"),
    "rest": ("📴", "адрес молчит, перебор остановлен", "muted"),
    "rest_over": ("📳", "адрес ответил без обхода", "good"),
    "portal": ("💳", "провайдер показывает свою страницу", "warn"),
    "portal_over": ("💳", "сайты снова открываются", "good"),
    "tunnel": ("🔐", "идёт через VPN, без обхода", "warn"),
    "tunnel_over": ("🔐", "VPN отключился", "good"),
    "relock": ("🔒", "закрепление возвращено", "good"),
    "part": ("🧩", "свой подбор для части сайта", "warn"),
    "hung": ("✂", "мёртвое соединение закрыто", "warn"),
    "resumed": ("↩", "ответ всё же продолжился", "good"),
    "chat_end": ("☎", "канал звонка закрыт", "muted"),
    "unjudged": ("❔", "оценить нечего", "muted"),
}

# что показывать в ленте: выбор стратегии для каждого соединения слишком частый
# (syn_broken остаётся в журнале: в ленте та же неудача уже стоит строкой «не сработала», а две строки об одном мешали)
FEED_KINDS = frozenset({"lock", "success", "fail", "unlock", "dpi_changed", "reset", "unreach", "dns_forged", "addr_blocked", "addr_fallback", "faster", "late", "storm", "torrent", "direct", "peers", "rest", "rest_over", "server", "refused", "srv_refuses", "browser_refuses", "line_down", "line_up", "provider_down", "provider_up", "portal", "portal_over", "tunnel", "tunnel_over", "relock", "part", "hung", "resumed"})
IMPORTANT_KINDS = frozenset({"lock", "unlock", "dpi_changed", "fail", "unreach", "storm", "server", "refused", "srv_refuses", "browser_refuses", "line_down", "line_up", "provider_down", "provider_up", "portal", "portal_over", "tunnel", "tunnel_over", "relock", "part", "hung", "resumed"})


# два-три слова в конце строки: без них жёлтая строка «rr1---sn-u14g55-5c… TLS» ничего не говорила (владелец 2026-12-22)
_KIND_SHORT = {
    "lock": "закреплена", "reset": "сайт забыт", "dpi_changed": "сменил блокировку", "unreach": "не принимает",
    "dns_forged": "подмена DNS", "addr_blocked": "адрес молчит", "addr_fallback": "другой адрес", "faster": "быстрее",
    "late": "всё же ответил", "storm": "поток без ответа", "torrent": "без обхода", "direct": "мимо движка", "peers": "не сайты", "server": "свой подбор",
    "refused": "взят запасной", "srv_refuses": "сервер отказал", "browser_refuses": "сертификат", "line_down": "линия стоит", "line_up": "линия ожила", "provider_down": "провайдер", "provider_up": "связь вернулась", "rest": "молчит", "rest_over": "ответил сам", "portal": "оплата или вход", "portal_over": "интернет вернулся", "tunnel": "через VPN", "tunnel_over": "VPN отключился",
    "relock": "вернулась", "part": "свой подбор", "hung": "замер, закрыт", "resumed": "продолжился",
    "chat_end": "закрыт рано", "unjudged": "без оценки",
}
_ROW_POOL = {"unknown": "UDP", "tcp_other": "TCP"}  # полное имя протокола — в подсказке
_FULL_NAME = re.compile(r"[a-z0-9_-]+(?:\.[a-z0-9_-]+)+", re.IGNORECASE)
_MS = re.compile(r"ответ через (\d+) мс")
_PING = re.compile(r"пинг ([\d,]+) (мс|с)\b")
_DOWN = re.compile(r"↓(\d+) (Б|КБ)")
_SPEED = re.compile(r"(\d+) КБ/с")


def _full_name(event: dict, details: str) -> str:
    """Полное имя сервера (rr1---sn-u14g55-5c.googlevideo.com), если сайт изучается под общим (googlevideo.com).
    Живое событие несёт его в поле sni, строка сохранённого журнала — первым в подробностях."""
    name = str(event.get("sni") or "") or details.split(" · ", 1)[0].strip()
    return name if _FULL_NAME.fullmatch(name) and not name.replace(".", "").isdigit() else ""


def _size(kb: float) -> str:
    """Сколько пришло от сервера, коротко: «17 КБ», «6,1 МБ»."""
    if kb < 1024:
        return f"{max(1, round(kb))} КБ"
    return f"{kb / 1024:.1f} МБ".replace(".", ",")


def _numbers(event: dict, details: str) -> tuple[str, str, str]:
    """(время ответа или пинг, сколько пришло, скорость) для строки ленты; «» — неизвестно."""
    def number(key: str) -> float:
        try:
            return float(event.get(key) if event.get(key) is not None else -1)
        except (TypeError, ValueError):
            return -1.0

    if "ttfb" not in event and "ping" not in event:  # строка сохранённого журнала: числа только в подробностях
        ping, answer, down, speed = _PING.search(details), _MS.search(details), _DOWN.search(details), _SPEED.search(details)
        wait = f"{ping[1]} {ping[2]}" if ping else (f"{answer[1]} мс" if answer else "")
        got = _size(int(down[1]) / (1024 if down[2] == "Б" else 1)) if down and int(down[1]) else ""
        return wait, got, speed_text(int(speed[1])) if speed else ""
    ms = number("ping") if number("pings") > 0 else number("ttfb")
    if ms < 0:
        wait = ""
    else:
        wait = f"{round(ms)} мс" if ms < 1000 else f"{ms / 1000:.1f} с".replace(".", ",")
    got = _size(number("in") / 1024) if number("in") > 0 else ""
    speed = speed_text(number("kbs")) if number("kbs") > 0 and str(event.get("why") or "") in ("big", "throttled", "cut") else ""
    return wait, got, speed


@dataclass(frozen=True)
class FeedLine:
    kind: str
    host: str
    pool: str
    text: str     # для поиска и копирования
    html: str     # строка таблицы ленты (<tr>…</tr>) для показа
    low: str = "" # text в нижнем регистре: поиск не пересчитывает его на каждой отрисовке
    # части строки для ленты-списка (ui/feed_view рисует их сама, без HTML)
    stamp: str = ""
    icon: str = ""
    tone: str = "fg"
    word: str = ""
    pool_title: str = ""
    strategy: str = ""
    counts: str = ""
    reason: str = ""
    details: str = ""
    short: str = ""   # «обрыв 17 КБ», «тишина»: only failures show it in the row
    app: str = ""     # the program that opened the connection (chrome.exe, a game)
    name: str = ""    # что показать в строке: полное имя сервера без пометки IPv6
    site: str = ""    # под каким именем сайт изучается, если оно другое
    v6: bool = False
    row_pool: str = ""
    wait: str = ""    # время ответа, у звонка — пинг
    got: str = ""     # сколько пришло от сервера
    short_tone: str = ""
    call: bool = False  # wait — это пинг звонка


def _stamp(event: dict) -> str:
    try:
        return datetime.fromtimestamp(float(event.get("t") or 0)).strftime("%H:%M:%S")
    except (OverflowError, OSError, ValueError):
        return ""


def feed_line(event: dict, colors: dict[str, str], kinds=FEED_KINDS) -> FeedLine | None:
    kind = str(event.get("ev") or "")
    if kind not in kinds:
        return None
    icon, word, tone = _KINDS[kind]
    host = str(event.get("host") or "")
    pool = str(event.get("pool") or "")
    pool_title = POOL_TITLES.get(pool, pool.upper())
    strategy = str(event.get("strategy") or "")
    stamp = str(event.get("stamp") or "") or _stamp(event)
    ok, fail, n = (int(round(float(event.get(key) or 0))) for key in ("ok", "fail", "n"))
    counts = reason = details = ""
    if kind == "dpi_changed":
        reason = f"сброшено закреплений: {n}"
    elif kind in ("success", "fail"):
        counts = f"✓{ok} ✗{fail}"
        reason = str(event.get("reason") or "") or why_text(event)
        kind_text = block_kind(event) if kind == "fail" and not event.get("reason") else ""
        if kind_text:
            reason = f"{reason}: {kind_text}" if reason else kind_text
        if kind == "fail" and n == 1 and not event.get("reason"):
            reason = f"{OWN_SERVER_NOTE}: {reason}" if reason else OWN_SERVER_NOTE
        details = str(event.get("details") or "") or details_text(event)
    elif kind == "lock":
        reason = f"после {n} проверок" if n else ""
    elif kind == "unlock":
        reason = unlock_reason(n) + unlock_facts(event)
    elif kind == "choose":
        reason = str(event.get("reason") or "") or choose_reason(n, host, event)
    elif kind == "faster":
        reason = str(event.get("reason") or "") or f"вместо {event.get('from') or '?'}: {faster_text(event)}"
    elif kind == "late":
        reason = str(event.get("reason") or "") or late_text(event)
    elif kind in ("line_down", "line_up"):
        reason = line_text(event)
    elif kind in ("provider_down", "provider_up"):
        reason = provider_words(event)
    elif kind in ("rest", "rest_over"):
        reason = rest_text(event) if kind == "rest" else rest_over_text(event)
        details = str(event.get("details") or "") or details_text({"ip": event.get("ip"), "port": event.get("port")})
    elif kind in ("portal", "portal_over"):
        reason = portal_text(event)
    elif kind in ("tunnel", "tunnel_over"):
        reason = tunnel_text(event)
    elif kind == "relock":
        reason = str(event.get("reason") or "") or relock_text(event)
    elif kind in ("hung", "resumed"):
        reason = str(event.get("reason") or "") or hang_text(event)
        details = str(event.get("details") or "") or details_text({"ip": event.get("ip"), "port": event.get("port")})
    elif kind == "part":
        reason = str(event.get("reason") or "") or part_text(event)
        details = str(event.get("details") or "") or details_text({"ip": event.get("ip"), "port": event.get("port")})
    elif kind == "addr_blocked":
        reason = str(event.get("reason") or "") or addr_blocked_text(event)
    elif kind == "addr_fallback":
        reason = str(event.get("reason") or "") or addr_fallback_text(event)
    elif kind == "storm":
        reason = str(event.get("reason") or "") or storm_text(event)
    elif kind == "peers":
        reason = str(event.get("reason") or "") or peers_text(event)
    elif kind == "torrent":
        reason = str(event.get("reason") or "") or torrent_text(event)
    elif kind == "direct":
        reason = str(event.get("reason") or "") or direct_text(event)
        details = str(event.get("details") or "") or details_text({"ip": event.get("ip"), "port": event.get("port")})
    elif kind == "server":
        reason = str(event.get("reason") or "") or server_text(event)
    elif kind == "srv_refuses":
        reason = str(event.get("reason") or "") or srv_refuses_text(event)
    elif kind == "browser_refuses":
        reason = str(event.get("reason") or "") or browser_refuses_text(event)
    elif kind == "refused":
        reason = str(event.get("reason") or "") or refused_text(event)
    elif kind == "dns_forged":
        reason = str(event.get("reason") or "") or dns_forged_text(str(event.get("ip") or ""))
    elif kind == "unreach":
        reason = str(event.get("reason") or "") or unreach_text(event)
        where = str(event.get("details") or "") or details_text({"ip": event.get("ip"), "port": event.get("port")})
        if not host:
            host = where
        elif where != host:
            details = where
    # googlevideo.com — тысячи разных серверов: в строке стоит тот, о котором речь (владелец 2026-12-22: «надо писать
    # конкретный гуглвидео, ведь у него есть подадрес»)
    base, v6 = site_name(host), host.endswith(V6_TAG)
    full = _full_name(event, details) if base and "/" not in base else ""
    name, site = (full, base) if full and full.lower() != base.lower() else (base, "")
    if site and details.startswith(full):
        details = details[len(full):].removeprefix(" · ")
    wait, got, speed = _numbers(event, details) if kind in ("success", "fail", "late") else ("", "", "")
    host = site_label(name + V6_TAG if v6 else name)  # rutracker.org#6 reads «rutracker.org (IPv6)»: IPv6 is learned apart
    app = str(event.get("app") or "").strip()
    text = " ".join(part for part in (stamp, icon, host, f"({site})" if site else "", f"[{pool_title}]" if pool_title else "", f"‹{app}›" if app else "", word, strategy, counts, f"· {reason}" if reason else "", f"| {details}" if details else "") if part)
    esc = html.escape
    color = colors.get(tone, colors.get("fg", "#ccc"))
    muted = colors.get("muted", "#888")
    fg = colors.get("fg", "#ddd")
    chip = colors.get("chip", "#3a3a3a")
    mono = "font-family:Consolas,'Cascadia Mono',monospace;"
    cells = [
        f'<td nowrap style="color:{muted};{mono}">{esc(stamp)}</td>',
        f'<td nowrap align="center" style="color:{color};font-weight:600">{esc(icon)}</td>',
        f'<td nowrap><b>{esc(host)}</b></td>',
        f'<td nowrap><span style="background:{chip};color:{fg};">&nbsp;{esc(pool_title)}&nbsp;</span></td>' if pool_title else "<td></td>",
        f'<td nowrap style="color:{muted}">{esc(app)}</td>',
        f'<td nowrap style="color:{color}">{esc(word)}</td>',
        f'<td style="color:{muted};{mono}">{esc(strategy)}</td>',
        f'<td nowrap style="color:{muted};{mono}">{esc(counts)}</td>',
        f'<td style="color:{fg}">{esc(reason)}' + (f'<br><span style="color:{muted};font-size:small">{esc(details)}</span>' if details else "") + "</td>",
    ]
    return FeedLine(kind=kind, host=host, pool=pool, text=text, html="<tr>" + "".join(cells) + "</tr>", low=text.lower(),
        stamp=stamp, icon=icon, tone=tone, word=word, pool_title=pool_title, strategy=strategy, counts=counts, reason=reason, details=details, app=app,
        short=_row_words(kind, event, reason, speed, n), short_tone="muted" if kind in ("success", "lock") else "",
        name=name, site=site, v6=v6, row_pool=_ROW_POOL.get(pool, pool_title), wait=wait, got=got, call=bool(wait) and bool(ping_text(event) or "пинг " in details),
    )


def _row_words(kind: str, event: dict, reason: str, speed: str, n: int) -> str:
    """Конец строки ленты: у неудачи причина, у удачи скорость, у остальных событий — что случилось."""
    if kind == "fail":
        return short_reason(event)
    if kind == "success":
        return speed
    if kind == "choose":
        return reason
    if kind == "unlock":
        return unlock_reason(n) or "закрепление снято"
    return _KIND_SHORT.get(kind, "")


def feed_table(lines: list[FeedLine]) -> str:
    """The rows as one HTML table: columns stay aligned and long reasons wrap inside their own column."""
    return '<table width="100%" cellspacing="0" cellpadding="5">' + "".join(line.html for line in lines) + "</table>"


# lines of a session log (native_events.format_event) back into events, to draw them like the live feed
_POOL_BY_TITLE = {key.upper(): key for key in POOL_TITLES}
_LOG_RE = re.compile(
    r"^\[(?P<stamp>\d\d:\d\d:\d\d)\]\s+\S+\s+(?P<kind>SUCCESS|FAIL|LOCKED|UNLOCKED|RELOCKED|RESET|TRY|UNREACHABLE|DNS FORGED|ADDRESS BLOCKED|ADDRESS SILENT|ADDRESS|FASTER|LATE|STORM|TORRENT|DIRECT|PEERS|SERVER REFUSES|BROWSER REFUSES|SERVER|REFUSED|PART|HUNG|RESUMED|CHAT END|NO VERDICT|SYN BROKEN):\s+(?P<host>\S+)(?P<v6>\s+\(IPv6\))?\s+\[(?P<pool>[^\]]+)\](?:\s+‹(?P<app>[^›]+)›)?"
    r"(?:\s+strategy=(?P<s1>\S+)\s+\((?P<ok>\d+)✓/(?P<fail>\d+)✗\)(?:\s+—\s+(?P<reason>.*))?"
    r"|\s+strategy=(?P<s4>\S+)(?:\s+—\s+(?P<why4>.*))?$"
    r"|\s+—\s+(?P<why5>.*)$"
    r"|\s+=\s+strategy\s+(?P<s6>\S+)\s+вместо\s+(?P<from>\S+)\s+—\s+(?P<why6>.*)$"
    r"|\s+=\s+strategy\s+(?P<s7>\S+)\s+—\s+(?P<why7>.*)$"
    r"|\s+=\s+strategy\s+(?P<s2>\S+)\s+\((?P<n>\d+)\s+провер\S*\)(?:\s+\|\s+(?P<where2>\S+))?"
    r"|\s+\(strategy\s+(?P<s3>[^,)]+)(?:,\s+(?:(?P<un>\d+)\s+неудач[^)]*|(?P<cut>обрыв по объёму)|(?P<quic>застрял QUIC)|(?P<refused>браузер отверг ответ|стратегия сломала соединение)|(?P<stub>заглушка провайдера вместо сайта)))?\)(?:\s+\|\s+(?P<where3>\S+))?)?\s*$"
)
_LOG_KIND = {"SYN BROKEN": "syn_broken", "PART": "part", "HUNG": "hung", "RESUMED": "resumed", "CHAT END": "chat_end", "NO VERDICT": "unjudged", "RELOCKED": "relock", "SUCCESS": "success", "FAIL": "fail", "LOCKED": "lock", "UNLOCKED": "unlock", "RESET": "reset", "TRY": "choose", "UNREACHABLE": "unreach", "DNS FORGED": "dns_forged", "ADDRESS BLOCKED": "addr_blocked", "ADDRESS SILENT": "addr_blocked", "ADDRESS": "addr_fallback", "FASTER": "faster", "LATE": "late", "STORM": "storm", "TORRENT": "torrent", "DIRECT": "direct", "PEERS": "peers", "SERVER": "server", "REFUSED": "refused", "SERVER REFUSES": "srv_refuses", "BROWSER REFUSES": "browser_refuses"}


def parse_log_line(line: str) -> dict | None:
    """One line of a session log as an event; None for engine and info lines."""
    match = _LOG_RE.match(str(line or "").strip())
    if not match:
        return None
    g = match.groupdict()
    return {
        "ev": _LOG_KIND[g["kind"]],
        "stamp": g["stamp"],
        "host": g["host"] + (V6_TAG if g["v6"] else ""),
        "pool": _POOL_BY_TITLE.get(g["pool"].upper(), g["pool"].lower()),
        "strategy": g["s1"] or g["s2"] or g["s3"] or g["s4"] or g["s6"] or g["s7"] or "",
        "from": g["from"] or "",
        "app": g["app"] or "",
        "sni": g["where2"] or g["where3"] or "",
        "ok": g["ok"] or 0,
        "fail": g["fail"] or 0,
        "n": -1 if g["cut"] else (-2 if g["quic"] else (-3 if g["refused"] else (-4 if g["stub"] else (g["n"] or g["un"] or 0)))),
        "reason": (f"вместо {g['from']}: {g['why6']}" if g["why6"] else (g["reason"] or g["why4"] or g["why5"] or g["why7"] or "").split(" | ", 1)[0]),
        "details": (g["reason"] or g["why4"] or g["why5"] or "").split(" | ", 1)[1] if " | " in (g["reason"] or g["why4"] or g["why5"] or "") else "",
    }


def log_lines(text: str, colors: dict[str, str]) -> tuple[list[str], list[FeedLine]]:
    """A session log as (engine and info lines, feed lines oldest first) for the fast list view."""
    head, lines = [], []
    for raw in str(text or "").splitlines():
        event = parse_log_line(raw)
        # the run log shows the choices too: why each strategy was tried (the live feed hides them)
        line = feed_line(event, colors, FEED_KINDS | {"choose"}) if event else None
        if line is not None:
            lines.append(line)
        elif raw.strip() and event is None:
            head.append(raw.strip())
    return head, lines


def log_html(text: str, colors: dict[str, str]) -> str:
    """A session log drawn like the live feed: events as table rows (newest first), engine lines grey on top."""
    muted = colors.get("muted", "#888")
    events, other = [], []
    for raw in str(text or "").splitlines():
        event = parse_log_line(raw)
        line = feed_line(event, colors) if event else None
        if line is not None:
            events.append(line)
        elif raw.strip():
            other.append(html.escape(raw.strip()))
    head = (f'<p style="color:{muted};font-family:Consolas,monospace;">' + "<br>".join(other) + "</p>") if other else ""
    return head + feed_table(list(reversed(events)))


def matches(line: FeedLine, *, text: str, only_important: bool) -> bool:
    if only_important and line.kind not in IMPORTANT_KINDS:
        return False
    needle = str(text or "").strip().lower()
    return not needle or needle in (line.low or line.text.lower())
