"""Очередь отчётов на диске: строки JSON, запись через временный файл. Не больше 5 МБ и 7 дней, старое уходит первым."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

MAX_BYTES = 5 * 1024 * 1024
MAX_AGE_S = 7 * 86400


class DiskQueue:
    def __init__(self, path: Path, *, clock=time.time) -> None:
        self.path = path
        self._clock = clock
        self._lock = threading.Lock()

    def _read(self) -> list[dict]:
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            return []
        rows = []
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and isinstance(row.get("e"), dict):
                rows.append(row)
        return rows

    def _write(self, rows: list[dict]) -> None:
        now = self._clock()
        rows = [r for r in rows if now - float(r.get("at") or now) <= MAX_AGE_S]
        lines = [json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows]
        while lines and sum(len(x.encode()) + 1 for x in lines) > MAX_BYTES:
            lines.pop(0)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text("".join(x + "\n" for x in lines), encoding="utf-8")
        tmp.replace(self.path)

    def append(self, events: list[dict]) -> None:
        if not events:
            return
        with self._lock:
            now = self._clock()
            self._write(self._read() + [{"at": now, "e": e} for e in events])

    def peek(self, limit: int) -> list[dict]:
        with self._lock:
            return [r["e"] for r in self._read()[:max(1, limit)]]

    def drop(self, count: int) -> None:
        with self._lock:
            self._write(self._read()[count:])

    def __len__(self) -> int:
        with self._lock:
            return len(self._read())
