"""Сколько времени пользователь ничего не делает мышью и клавиатурой.

Нужно задачам, которые занимают GUI-поток на десятки миллисекунд (сборка
скрытой страницы): в паузе такой рывок никто не заметит, а во время движения
мыши или клика он превращается в «программа подлагивает».

Откуда берётся счётчик, решает платформа (``Platform.desktop``); здесь только вход для остальной программы.
"""

from __future__ import annotations

from utils.hidden_errors import hidden_error


def user_idle_ms() -> int | None:
    """Миллисекунды с последнего ввода. None — система не умеет ответить."""
    try:
        from platforms import current

        return current().desktop.user_idle_ms()
    except Exception:
        hidden_error()
        return None


__all__ = ["user_idle_ms"]
