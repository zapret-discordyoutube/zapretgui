"""Строки ленты событий оркестратора для страницы: чистые функции (без Qt и ввода-вывода)."""

from __future__ import annotations

import html
from dataclasses import dataclass
from datetime import datetime

from orchestra.control import POOL_TITLES
from orchestra.native_events import why_text

# вид события: значок, слово, ключ цвета
_KINDS = {
    "lock": ("🔒", "закреплена", "good"),
    "success": ("✓", "сработала", "good"),
    "fail": ("✗", "не сработала", "bad"),
    "unlock": ("🔓", "закрепление снято", "warn"),
    "dpi_changed": ("⚠", "провайдер сменил блокировку", "warn"),
    "reset": ("↺", "сайт забыт", "muted"),
    "choose": ("→", "пробует", "muted"),
}

# что показывать в ленте: выбор стратегии для каждого соединения слишком частый
FEED_KINDS = frozenset({"lock", "success", "fail", "unlock", "dpi_changed", "reset"})
IMPORTANT_KINDS = frozenset({"lock", "unlock", "dpi_changed", "fail"})


@dataclass(frozen=True)
class FeedLine:
    kind: str
    host: str
    pool: str
    text: str     # для поиска и копирования
    html: str     # для показа


def _stamp(event: dict) -> str:
    try:
        return datetime.fromtimestamp(float(event.get("t") or 0)).strftime("%H:%M:%S")
    except (OverflowError, OSError, ValueError):
        return ""


def feed_line(event: dict, colors: dict[str, str]) -> FeedLine | None:
    kind = str(event.get("ev") or "")
    if kind not in FEED_KINDS:
        return None
    icon, word, tone = _KINDS[kind]
    host = str(event.get("host") or "")
    pool = str(event.get("pool") or "")
    pool_title = POOL_TITLES.get(pool, pool.upper())
    strategy = str(event.get("strategy") or "")
    stamp = _stamp(event)
    ok, fail, n = (int(round(float(event.get(key) or 0))) for key in ("ok", "fail", "n"))
    if kind == "dpi_changed":
        tail = f"сброшено закреплений: {n}"
    elif kind in ("success", "fail"):
        reason = why_text(event)
        tail = f"{strategy}  ✓{ok} ✗{fail}" + (f"  · {reason}" if reason else "")
    elif kind == "lock":
        tail = f"{strategy}  после {n} проверок" if n else strategy
    elif kind == "unlock":
        tail = f"{strategy}  {n} неудач подряд" if n else strategy
    else:
        tail = ""
    text = f"{stamp} {icon} {host} [{pool_title}] {word} {tail}".strip()
    esc = html.escape
    color = colors.get(tone, colors.get("fg", "#ccc"))
    muted = colors.get("muted", "#888")
    parts = [
        f'<span style="color:{muted}">{esc(stamp)}</span>',
        f'<span style="color:{color}">{esc(icon)}</span>',
    ]
    if host:
        parts.append(f"<b>{esc(host)}</b>")
    if pool_title:
        chip = colors.get("chip", "#3a3a3a")
        parts.append(f'<span style="background:{chip};color:{colors.get("fg", "#ddd")};">&nbsp;{esc(pool_title)}&nbsp;</span>')
    parts.append(f'<span style="color:{color}">{esc(word)}</span>')
    if tail:
        parts.append(f'<span style="font-family:Consolas,monospace;color:{muted}">{esc(tail)}</span>')
    return FeedLine(kind=kind, host=host, pool=pool, text=text, html="&nbsp; ".join(parts))


def matches(line: FeedLine, *, text: str, only_important: bool) -> bool:
    if only_important and line.kind not in IMPORTANT_KINDS:
        return False
    needle = str(text or "").strip().lower()
    return not needle or needle in line.text.lower()
