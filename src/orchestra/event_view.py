"""Строки ленты событий оркестратора для страницы: чистые функции (без Qt и ввода-вывода)."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import datetime

from orchestra.control import POOL_TITLES
from orchestra.native_events import V6_TAG, block_kind, choose_reason, details_text, faster_text, hang_text, late_text, short_reason, OWN_SERVER_NOTE, refused_text, site_label, srv_refuses_text, unlock_reason, server_text, storm_text, torrent_text, unlock_facts, unreach_text, dns_forged_text, addr_blocked_text, addr_fallback_text, why_text, line_text, part_text, relock_text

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
    "server": ("🧭", "свой подбор для сервера", "warn"),
    "refused": ("🚪", "сервер закрыт, взят запасной", "warn"),
    "srv_refuses": ("🙅", "сервер сам отказывает", "warn"),
    "line_down": ("📶", "линия стоит", "warn"),
    "line_up": ("📶", "линия отвечает", "good"),
    "relock": ("🔒", "закрепление возвращено", "good"),
    "part": ("🧩", "свой подбор для части сайта", "warn"),
    "hung": ("✂", "мёртвое соединение закрыто", "warn"),
    "resumed": ("↩", "ответ всё же продолжился", "good"),
}

# что показывать в ленте: выбор стратегии для каждого соединения слишком частый
FEED_KINDS = frozenset({"lock", "success", "fail", "unlock", "dpi_changed", "reset", "unreach", "dns_forged", "addr_blocked", "addr_fallback", "faster", "late", "syn_broken", "storm", "torrent", "server", "refused", "srv_refuses", "line_down", "line_up", "relock", "part", "hung", "resumed"})
IMPORTANT_KINDS = frozenset({"lock", "unlock", "dpi_changed", "fail", "unreach", "storm", "server", "refused", "srv_refuses", "line_down", "line_up", "relock", "part", "hung", "resumed"})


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
    elif kind == "torrent":
        reason = str(event.get("reason") or "") or torrent_text(event)
    elif kind == "server":
        reason = str(event.get("reason") or "") or server_text(event)
    elif kind == "srv_refuses":
        reason = str(event.get("reason") or "") or srv_refuses_text(event)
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
    host = site_label(host)  # rutracker.org#6 reads «rutracker.org (IPv6)»: IPv6 is learned apart
    app = str(event.get("app") or "").strip()
    text = " ".join(part for part in (stamp, icon, host, f"[{pool_title}]" if pool_title else "", f"‹{app}›" if app else "", word, strategy, counts, f"· {reason}" if reason else "", f"| {details}" if details else "") if part)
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
        short=short_reason(event) if kind == "fail" else ("сменил блокировку" if kind == "dpi_changed" else (reason if kind == "choose" else "")),
    )


def feed_table(lines: list[FeedLine]) -> str:
    """The rows as one HTML table: columns stay aligned and long reasons wrap inside their own column."""
    return '<table width="100%" cellspacing="0" cellpadding="5">' + "".join(line.html for line in lines) + "</table>"


# lines of a session log (native_events.format_event) back into events, to draw them like the live feed
_POOL_BY_TITLE = {key.upper(): key for key in POOL_TITLES}
_LOG_RE = re.compile(
    r"^\[(?P<stamp>\d\d:\d\d:\d\d)\]\s+\S+\s+(?P<kind>SUCCESS|FAIL|LOCKED|UNLOCKED|RELOCKED|RESET|TRY|UNREACHABLE|DNS FORGED|ADDRESS BLOCKED|ADDRESS SILENT|ADDRESS|FASTER|LATE|STORM|TORRENT|SERVER REFUSES|SERVER|REFUSED|PART|HUNG|RESUMED):\s+(?P<host>\S+)(?P<v6>\s+\(IPv6\))?\s+\[(?P<pool>[^\]]+)\](?:\s+‹(?P<app>[^›]+)›)?"
    r"(?:\s+strategy=(?P<s1>\S+)\s+\((?P<ok>\d+)✓/(?P<fail>\d+)✗\)(?:\s+—\s+(?P<reason>.*))?"
    r"|\s+strategy=(?P<s4>\S+)(?:\s+—\s+(?P<why4>.*))?$"
    r"|\s+—\s+(?P<why5>.*)$"
    r"|\s+=\s+strategy\s+(?P<s6>\S+)\s+вместо\s+(?P<from>\S+)\s+—\s+(?P<why6>.*)$"
    r"|\s+=\s+strategy\s+(?P<s7>\S+)\s+—\s+(?P<why7>.*)$"
    r"|\s+=\s+strategy\s+(?P<s2>\S+)\s+\((?P<n>\d+)\s+провер\S*\)"
    r"|\s+\(strategy\s+(?P<s3>[^,)]+)(?:,\s+(?:(?P<un>\d+)\s+неудач[^)]*|(?P<cut>обрыв по объёму)|(?P<quic>застрял QUIC)|(?P<refused>браузер отверг ответ|стратегия сломала соединение)|(?P<stub>заглушка провайдера вместо сайта)))?\))?\s*$"
)
_LOG_KIND = {"PART": "part", "HUNG": "hung", "RESUMED": "resumed", "RELOCKED": "relock", "SUCCESS": "success", "FAIL": "fail", "LOCKED": "lock", "UNLOCKED": "unlock", "RESET": "reset", "TRY": "choose", "UNREACHABLE": "unreach", "DNS FORGED": "dns_forged", "ADDRESS BLOCKED": "addr_blocked", "ADDRESS SILENT": "addr_blocked", "ADDRESS": "addr_fallback", "FASTER": "faster", "LATE": "late", "STORM": "storm", "TORRENT": "torrent", "SERVER": "server", "REFUSED": "refused", "SERVER REFUSES": "srv_refuses"}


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
        elif raw.strip():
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
