"""Ошибки и предупреждения журнала для автоотчётов: каждая уходит на сервер сразу, с местом в коде и строками вокруг.

Владелец 2026-12-25: «в идеале не должно быть никаких ошибок и никаких предупреждений» — значит, все они должны лежать
одним списком в базе отчётов, а не искаться в журналах. До этого предупреждения не отправлялись вовсе, а ошибка приходила
одной строкой, и за тем, что было до неё, приходилось просить целый журнал.

Одинаковые (то же место в коде и тот же текст без имён, адресов и чисел) складываются: первая за запуск уходит сразу,
повторы — раз в десять минут счётчиком.
"""

from __future__ import annotations

import re
import sys
import time

from reports.sanitize import clean

REPEAT_S = 600
MAX_KINDS = 300        # видов за запуск: сломанный цикл с новым текстом каждый раз не забивает очередь
MAX_CONTEXTS = 60      # к скольким видам за запуск прикладываются строки журнала
LINES_BEFORE, LINES_AFTER, LINE_CHARS = 15, 6, 280

# до конца пути: пробелы и «(x86)» внутри него — его часть, а « — », «: », запятая и закрывающая скобка — уже нет
_PATH = re.compile(r"(?i)(?:\b[a-z]:|\\\\)[\\/](?:(?! [—-] |: )[^\r\n\"'|*?;,)]|\)(?=[\\/]))*")
_QUOTED = re.compile(r"«[^»]*»|\"[^\"]*\"|'[^']*'|‹[^›]*›|“[^”]*”")
_NUMBER = re.compile(r"(?<![\w])[-+]?\d+(?:[.,:]\d+)*(?:[a-zа-яё%°]{1,3}\b)?", re.IGNORECASE)
_NAME = re.compile(r"\b[\w-]+(?:\.[\w-]+)+\b(?!\()")
_DIGITS = re.compile(r"\d+")
_LIST = re.compile(r"(<name>|<q>|#)(?:\s*[,;/]\s*(?:<name>|<q>|#))+")
_OWN = ("log.", "logging", "reports.")


def severity(level: str) -> str:
    """critical / error / warning, пусто — обычная строка. Уровни журнала бывают со значками: «🔁❌ ERROR»."""
    text = str(level or "").upper()
    if "CRITICAL" in text or "КРИТ" in text:
        return "critical"
    if "ERROR" in text or "ОШИБ" in text:
        return "error"
    return "warning" if "WARN" in text or "ВНИМ" in text else ""


def pattern_of(message: str) -> str:
    """Текст без того, что у каждого своё: путей, имён, адресов, чисел. Хвост в скобках после начала фразы — подробности."""
    text = str(message or "").strip().split("\n", 1)[0][:600]
    text = _QUOTED.sub("<q>", _PATH.sub("<path>", text))
    text = _DIGITS.sub("#", _NAME.sub("<name>", _NUMBER.sub("#", text)))
    text = _LIST.sub(r"\1", text)  # один адрес или пять — та же беда
    at = text.find(" (", 30)
    return re.sub(r"\s+", " ", text[:at] if at > 0 else text)[:160]


def place_of_caller() -> str:
    """Кто написал строку: «модуль.функция» первого кадра не из журнала и не из отчётов."""
    frame = sys._getframe(1)
    while frame is not None:
        name = str(frame.f_globals.get("__name__") or "")
        if name and not name.startswith(_OWN) and name != "log":
            return f"{name}.{frame.f_code.co_name}"[:160]
        frame = frame.f_back
    return ""


def context_of(message: str, journal: str) -> list[str]:
    """Строки журнала вокруг последней записи с этим текстом; служебные замеры времени («⏱») не берутся."""
    first = str(message or "").strip().split("\n", 1)[0]
    if not first:
        return []
    lines = journal.splitlines()
    at = next((i for i in range(len(lines) - 1, -1, -1) if first in lines[i]), -1)
    if at < 0:
        return []
    plain = [i for i in range(len(lines)) if i == at or (lines[i].strip() and "⏱" not in lines[i])]
    here = plain.index(at)
    return [clean(lines[i])[:LINE_CHARS] for i in plain[max(0, here - LINES_BEFORE): here + LINES_AFTER + 1]]


class IssueBook:
    """Не защищён замком: им пользуется Collector под своим."""

    def __init__(self, *, clock=time.time) -> None:
        self._clock = clock
        self._rows: dict[tuple, dict] = {}   # ещё не отправленное
        self._sent: dict[tuple, float] = {}  # когда этот вид ушёл в последний раз
        self._contexts = 0

    def add(self, kind: str, type_: str, message: str, frames: list[str], problem=None) -> bool:
        """True — такого в этом запуске ещё не было: отправить сразу. problem — тип и критичность (log.problem_types)."""
        key = (type_, tuple(frames))
        row = self._rows.get(key)
        if row is not None:
            row["count"] += 1
            return False
        first = key not in self._sent
        if first and len(self._sent) + len(self._rows) >= MAX_KINDS:
            return False
        self._rows[key] = {"kind": kind, "type": type_, "message": str(message or "")[:400], "frames": list(frames),
                           "count": 1, "t": int(self._clock())}
        if problem is not None:
            self._rows[key].update(problem=problem.type, severity=problem.severity)
        if first and self._contexts < MAX_CONTEXTS:
            self._contexts += 1
            self._rows[key]["fresh"] = True  # строки журнала вокруг добавит Service: к отправке есть и следующие
        return first

    def pending(self) -> bool:
        return bool(self._rows)

    def take(self, *, force: bool = False) -> list[dict]:
        now, out = self._clock(), []
        for key in [k for k in self._rows if force or now - self._sent.get(k, -1e18) >= REPEAT_S]:
            out.append(self._rows.pop(key))
            self._sent[key] = now
        return out
