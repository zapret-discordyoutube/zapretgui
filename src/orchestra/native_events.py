"""События встроенного оркестратора: строки JSON, которые движок дописывает в файл.

Движок пишет их отдельным потоком (orch_events.c), по строке на событие:
{"t":1797504970,"ev":"lock","pool":"tls","host":"youtube.com","strategy":"fake_google","ok":3.00,"fail":0.00,"n":3}
Программа читает новые строки с конца файла и превращает их в строки журнала.
"""

from __future__ import annotations

import json
import os
from datetime import datetime


class EventTail:
    """Читает строки, которые появились в файле после прошлого вызова."""

    def __init__(self, path: str):
        self.path = str(path)
        self._offset = 0
        self._rest = b""

    def reset(self) -> None:
        self._offset = 0
        self._rest = b""

    def read(self) -> list[dict]:
        try:
            size = os.path.getsize(self.path)
        except OSError:
            return []
        if size < self._offset:
            # the file was started over
            self.reset()
        if size == self._offset:
            return []
        with open(self.path, "rb") as f:
            f.seek(self._offset)
            data = f.read(size - self._offset)
        self._offset += len(data)
        data = self._rest + data
        lines = data.split(b"\n")
        self._rest = lines.pop()
        events = []
        for raw in lines:
            raw = raw.strip()
            if not raw:
                continue
            try:
                event = json.loads(raw.decode("utf-8", errors="replace"))
            except ValueError:
                continue
            if isinstance(event, dict) and event.get("ev"):
                events.append(event)
        return events


# почему движок решил «сработала» или «не сработала» (поле why события)
WHY_TEXT = {
    "complete": "ответ пришёл целиком",
    "closed": "сервер закрыл соединение после ответа",
    "big": "получено {kb} КБ",
    "udp_answer": "есть ответ",
    "cut": "поток оборван на {kb} КБ",
    "silent": "сервер не ответил",
    "rst": "соединение сброшено",
    "alert": "отказ TLS",
    "gave_up": "браузер не дождался ответа",
    "retrans": "запрос уходил повторно без ответа",
    "no_answer": "нет ответа на запросы",
    "udp_no_answer": "нет ответа",
}


def why_text(event: dict) -> str:
    why = str(event.get("why") or "")
    template = WHY_TEXT.get(why, "")
    if not template:
        return ""
    try:
        kb = max(1, round(int(event.get("in") or 0) / 1024))
    except (TypeError, ValueError):
        kb = 0
    return template.format(kb=kb)


def _count(value) -> int:
    try:
        return int(round(float(value or 0)))
    except (TypeError, ValueError):
        return 0


def format_event(event: dict) -> str | None:
    """Строка журнала для события ; None для событий, которые журнал не показывает."""
    kind = str(event.get("ev") or "")
    pool = str(event.get("pool") or "").upper()
    host = str(event.get("host") or "")
    strategy = str(event.get("strategy") or "")
    try:
        stamp = datetime.fromtimestamp(float(event.get("t") or 0)).strftime("%H:%M:%S")
    except (OverflowError, OSError, ValueError):
        stamp = datetime.now().strftime("%H:%M:%S")
    ok, fail, n = _count(event.get("ok")), _count(event.get("fail")), _count(event.get("n"))
    why = why_text(event)
    why = f" — {why}" if why else ""
    if kind == "success":
        return f"[{stamp}] ✓ SUCCESS: {host} [{pool}] strategy={strategy} ({ok}✓/{fail}✗){why}"
    if kind == "fail":
        return f"[{stamp}] ✗ FAIL: {host} [{pool}] strategy={strategy} ({ok}✓/{fail}✗){why}"
    if kind == "lock":
        return f"[{stamp}] 🔒 LOCKED: {host} [{pool}] = strategy {strategy} ({n} проверок)"
    if kind == "unlock":
        reason = f", {n} неудач подряд" if n else ""
        return f"[{stamp}] 🔓 UNLOCKED: {host} [{pool}] (strategy {strategy}{reason})"
    if kind == "dpi_changed":
        return f"[{stamp}] ⚠️ DPI CHANGED [{pool}]: сброшено закреплений: {n}, оркестратор переучивается"
    if kind == "reset":
        return f"[{stamp}] 🔄 RESET: {host} [{pool}]"
    # choose : a strategy picked for a new connection, too many to show
    return None
