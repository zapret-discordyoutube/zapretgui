"""Виджет показан, а его собственных полей нет: не падать и записать, почему.

Автоотчёты 2026-12-21..25: в каждой версии у 2–5 человек вкладка «Zapret KVN» открывалась с «'ShimmerLabel' object has no
attribute '_enter_wait'» и «'MotionIcon' … '_twinkle_timer'». Повторить у себя не вышло, а строка не говорила главного:
виджет показали посреди его конструктора или поля у него уже отняла сборка мусора Python.
"""

from __future__ import annotations

import sys

_told: set[str] = set()


def is_built(widget, field: str) -> bool:
    """True — поле на месте, работать можно. False — причина записана в журнал (один раз на вид виджета)."""
    own = widget.__dict__
    if field in own:
        return True
    kind = type(widget).__name__
    if kind not in _told:
        _told.add(kind)
        callers, frame, building = [], sys._getframe(1), False
        while frame is not None and len(callers) < 12:
            building = building or (frame.f_code.co_name == "__init__" and frame.f_globals.get("__name__") == type(widget).__module__)
            callers.append(f"{str(frame.f_globals.get('__name__') or '').rsplit('.', 1)[-1]}.{frame.f_code.co_name}")
            frame = frame.f_back
        why = "его ещё строят" if building else "полей нет вовсе: их забрала сборка мусора" if not own else f"есть только {sorted(own)[:8]}"
        from log.log import log

        log(f"{kind} показан без поля «{field}»: {why}; вызов: {' < '.join(callers)}", "WARNING")
    return False


__all__ = ["is_built"]
