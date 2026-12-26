"""Копия своих знаний оркестратора перед тем, как их изменить целиком (владелец 2026-12-26: «сохранить свои знания, перед
тем как получить знания с другого компьютера — вдруг они окажутся плохими и захочется вернуться быстро»).

Копия делается сама перед приёмом чужих знаний и перед «Сбросить обучение», пока движок стоит: полная база рядом с
рабочей, в соседней папке. Хранятся три последние. «Вернуть» ставит знания такими, какими они были в минуту копии, и
копию удаляет; следующая по давности становится последней.

Без Qt: страница и команда зовут это через OrchestraService.
"""

from __future__ import annotations

import os
import re
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass

from log.log import log
from orchestra.native_store import OrchestraStore

KEEP = 3
RECEIVE, RESET = "receive", "reset"
WHY = {RECEIVE: "до знаний с другого устройства", RESET: "до сброса обучения"}
_TABLES = ("host_stat", "host_lock", "user_lock", "user_block", "strategy_stat")
_NAME = re.compile(r"^(\d{9,11})-(receive|reset)\.sqlite$")


@dataclass(frozen=True)
class KnowledgeCopy:
    made: float
    why: str
    sites: int
    path: str

    @property
    def text(self) -> str:
        return f"{time.strftime('%d.%m %H:%M', time.localtime(self.made))}, {WHY[self.why]}, сайтов: {self.sites}"


def _folder(store: OrchestraStore) -> str:
    # не в папке самой базы: на неё движок ставит метку «доступна программам без прав»
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(store.path))), "orchestra_copies")


def _copies(store: OrchestraStore) -> list[tuple[int, str, str]]:
    """[(когда, почему, путь)], новая первой."""
    try:
        names = os.listdir(_folder(store))
    except OSError:
        return []
    found = [(int(m[1]), m[2], os.path.join(_folder(store), name)) for name in names if (m := _NAME.match(name))]
    return sorted(found, reverse=True)


def last(store: OrchestraStore) -> KnowledgeCopy | None:
    for made, why, path in _copies(store):
        return KnowledgeCopy(float(made), why, OrchestraStore(path).counts()[0], path)
    return None


def save(store: OrchestraStore, why: str) -> bool:
    """Копия перед изменением. Пустую базу копировать незачем; False — копии нет, и менять знания можно только если их не было."""
    if store.is_empty():
        return False
    folder = _folder(store)
    os.makedirs(folder, exist_ok=True)
    made = max([int(time.time()), *(copy[0] + 1 for copy in _copies(store)[:1])])  # новая копия всегда последняя, и при переведённых назад часах
    path = os.path.join(folder, f"{made}-{why}.sqlite")
    part = path + ".part"
    try:
        with closing(sqlite3.connect(store.path, timeout=5)) as source, closing(sqlite3.connect(part)) as target:
            source.backup(target)
            target.execute("PRAGMA journal_mode=DELETE")  # один файл, без спутников -wal и -shm
        os.replace(part, path)
    except (OSError, sqlite3.Error):
        _remove(part)
        raise
    for _made, _why, old in _copies(store)[KEEP:]:
        _remove(old)
    log(f"Знания оркестратора: копия сохранена ({WHY[why]}), {os.path.getsize(path) / 1024:.0f} КБ", "INFO")
    return True


def bring_back(store: OrchestraStore) -> KnowledgeCopy:
    """Знания снова такие, как в последней копии; движок в это время стоит (runner.apply_user_change)."""
    copy = last(store)
    if copy is None:
        raise ValueError("Копии прежних знаний нет")
    store.add_learned([])  # столбцы скорости есть и в базе, которую движок ещё не открывал
    with closing(sqlite3.connect(store.path, timeout=5)) as con:
        con.execute("ATTACH DATABASE ? AS old", (copy.path,))
        with con:
            for table in _TABLES:
                here = [row[1] for row in con.execute(f"PRAGMA main.table_info({table})")]
                there = {row[1] for row in con.execute(f"PRAGMA old.table_info({table})")}
                names = ", ".join(name for name in here if name in there)
                con.execute(f"DELETE FROM main.{table}")
                if names:
                    con.execute(f"INSERT INTO main.{table}({names}) SELECT {names} FROM old.{table}")
        con.execute("DETACH DATABASE old")
    _remove(copy.path)
    log(f"Знания оркестратора: возвращены из копии ({copy.text})", "INFO")
    return copy


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


__all__ = ["KnowledgeCopy", "RECEIVE", "RESET", "bring_back", "last", "save"]
