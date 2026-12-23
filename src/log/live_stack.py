"""Стек чужого потока, который в это время продолжает работать.

Ходить по кадрам (``f_back``) обычным циклом нельзя: между двумя шагами поток-хозяин успевает выполнить свой код и
закончить функцию, кадр которой мы держим. В собранной программе это обрывалось падением «access violation» в самом
стороже зависаний (``traceback.walk_stack``; отчёты 22.0.1.80, .86, .87). Здесь вся цепочка кадров и номера строк берутся
вызовами, целиком написанными на C: пока они идут, Python потоки не переключает.
"""

from __future__ import annotations

import itertools
import linecache
import operator
import sys

Place = tuple[str, int, str]  # файл, строка, функция

_MAX_DEPTH = 200
_code_and_line = operator.attrgetter("f_code", "f_lineno")


def places_from(frame, depth: int = _MAX_DEPTH) -> list[Place]:
    """Места стека от текущей функции к началу потока."""
    if frame is None:
        return []
    chain: list = []
    try:
        # шаг по f_back от None кончается AttributeError: собранное до него остаётся в списке
        chain.extend(itertools.accumulate(itertools.repeat("f_back", max(0, depth - 1)), getattr, initial=frame))
    except AttributeError:
        pass
    if chain and chain[-1] is None:
        chain.pop()
    found = list(map(_code_and_line, chain))
    return [(code.co_filename, int(line or 0), code.co_name) for code, line in found]


def thread_places(ident: int | None, depth: int = _MAX_DEPTH) -> list[Place]:
    """Стек живого потока; пусто — такого потока нет."""
    return places_from(sys._current_frames().get(ident), depth)


def all_thread_places(depth: int = _MAX_DEPTH) -> dict[int, list[Place]]:
    return {ident: places_from(frame, depth) for ident, frame in sys._current_frames().items()}


def format_places(places: list[Place]) -> list[str]:
    """Как у ``traceback.format_stack``: начало потока сверху, при наличии исходника — его строка."""
    lines = []
    for file_name, line, name in reversed(places):
        text = linecache.getline(file_name, line).strip()
        lines.append(f'  File "{file_name}", line {line}, in {name}\n' + (f"    {text}\n" if text else ""))
    return lines


__all__ = ["Place", "all_thread_places", "format_places", "places_from", "thread_places"]
