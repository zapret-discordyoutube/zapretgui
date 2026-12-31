"""Сколько движок и программа записали на диск за время между двумя сводками журнала.

24.12.2026 пришла жалоба «движок ест SSD», а ответить было нечем: журнал про запись молчал. Замер на компьютере владельца
счётчиками Windows: 40 МБ и 20 тысяч записей за 35 минут, из них событий полмегабайта; остальное — база знаний, которая
переписывала одни и те же строки каждые 10 секунд (движок, orch_store.c: теперь пишутся только изменившиеся).
"""

from __future__ import annotations

import os
from datetime import datetime
from typing import Callable
from utils.hidden_errors import hidden_error

_MB = 1 << 20


def written(pid: int) -> tuple[int, int] | None:
    """(байт, раз) с запуска процесса; None — процесса уже нет или система не отвечает."""
    try:
        import psutil

        try:
            counters = psutil.Process(pid).io_counters()
        except psutil.NoSuchProcess:
            return None  # движок уже закрылся: сводка при остановке приходит и после него
        return int(counters.write_bytes), int(counters.write_count)
    except Exception:
        hidden_error()
        return None


class DiskUse:
    def __init__(self, ask: Callable[[int], tuple[int, int] | None] = written, own_pid: int | None = None) -> None:
        self._ask, self._own = ask, os.getpid() if own_pid is None else own_pid
        self._engine = 0
        self._before: dict[int, tuple[int, int]] = {}

    def start(self, engine_pid: int) -> None:
        """Движок только что запущен: его счётчики начинаются с нуля, у программы отсчёт с этого мига."""
        self._engine = engine_pid
        self._before = {engine_pid: (0, 0)}
        now = self._ask(self._own)
        if now is not None:
            self._before[self._own] = now

    def line(self, title: str) -> str:
        """Строка журнала; пусто — спросить не у кого (движок уже закрылся)."""
        parts = []
        for pid, name in ((self._engine, "движок"), (self._own, "программа")):
            now, before = self._ask(pid) if pid else None, self._before.get(pid)
            if now is None:
                continue
            self._before[pid] = now
            if before is not None:
                size, count = max(0, now[0] - before[0]), max(0, now[1] - before[1])
                parts.append(f"{name} {size / _MB:.1f}".replace(".", ",") + f" МБ (записей: {count})")
        return f"[{datetime.now():%H:%M:%S}] 💾 {title}: записано на диск — {', '.join(parts)}" if parts else ""


__all__ = ["DiskUse", "written"]
