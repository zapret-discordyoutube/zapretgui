"""Стек чужого потока, который в это время продолжает работать.

Кадр (``sys._current_frames``) можно взять только у собранной программы. Пока он у нас в руках, живы и переменные функции:
кисть QPainter, созданная в paintEvent, доживает до чужого потока, и Qt падает. Замер 26.12.2026: программа из исходников с
замерщиком «[GUI CPU]» умирала через 2–6 секунд (Linux 3.13 и Windows 3.14), без него открыла 2016 страниц. У Nuitka
переменные лежат не в кадре: 97 тысяч снимков собранной программы — ни одного падения. Поэтому из исходников стек читает
faulthandler: он смотрит на поток со стороны, одним вызовом C, и ничего не держит.

Ходить по кадрам (``f_back``) обычным циклом нельзя и в собранной: между двумя шагами поток-хозяин успевает закончить
функцию, кадр которой мы держим (падения в ``traceback.walk_stack``; отчёты 22.0.1.80, .86, .87). Там вся цепочка кадров и
номера строк берутся вызовами, целиком написанными на C: пока они идут, Python потоки не переключает.
"""

from __future__ import annotations

import faulthandler
import itertools
import linecache
import operator
import re
import sys
import tempfile
import threading

Place = tuple[str, int, str]  # файл, строка, функция

_MAX_DEPTH = 200
_COMPILED = "__compiled__" in globals()
_code_and_line = operator.attrgetter("f_code", "f_lineno")
_THREAD = re.compile(r"^(?:Current thread|Thread) 0x([0-9a-fA-F]+)")
_PLACE = re.compile(r'^  File "(.*)", line (\d+|\?\?\?) in (.*)$')
_dump_lock = threading.Lock()
_dump_file = None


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


def _dump() -> str:
    """Стеки всех потоков словами faulthandler. Файл один на программу: труба Windows могла бы заполниться и остановить всех."""
    global _dump_file
    with _dump_lock:
        if _dump_file is None:
            _dump_file = tempfile.TemporaryFile()
        _dump_file.seek(0)
        _dump_file.truncate()
        faulthandler.dump_traceback(_dump_file, all_threads=True)
        _dump_file.seek(0)
        return _dump_file.read().decode("utf-8", "replace")


def places_from_dump(text: str, depth: int = _MAX_DEPTH) -> dict[int, list[Place]]:
    found: dict[int, list[Place]] = {}
    places: list[Place] = []
    for line in text.splitlines():
        thread = _THREAD.match(line)
        if thread:
            places = found[int(thread.group(1), 16)] = []
            continue
        place = _PLACE.match(line)
        if place and len(places) < depth:
            places.append((place.group(1), int(place.group(2)) if place.group(2).isdigit() else 0, place.group(3)))
    return found


def thread_places(ident: int | None, depth: int = _MAX_DEPTH) -> list[Place]:
    """Стек живого потока; пусто — такого потока нет."""
    if not _COMPILED:
        return places_from_dump(_dump(), depth).get(ident, [])
    return places_from(sys._current_frames().get(ident), depth)


def all_thread_places(depth: int = _MAX_DEPTH) -> dict[int, list[Place]]:
    if not _COMPILED:
        return places_from_dump(_dump(), depth)
    return {ident: places_from(frame, depth) for ident, frame in sys._current_frames().items()}


def format_places(places: list[Place]) -> list[str]:
    """Как у ``traceback.format_stack``: начало потока сверху, при наличии исходника — его строка."""
    lines = []
    for file_name, line, name in reversed(places):
        text = linecache.getline(file_name, line).strip()
        lines.append(f'  File "{file_name}", line {line}, in {name}\n' + (f"    {text}\n" if text else ""))
    return lines


__all__ = ["Place", "all_thread_places", "format_places", "places_from", "places_from_dump", "thread_places"]
