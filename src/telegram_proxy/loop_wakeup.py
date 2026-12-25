"""Внутренняя связь цикла asyncio: по ней другие потоки будят его («остановись», «возьми новые настройки»).

На Windows это обычное соединение TCP программы с самой собой. Когда антивирус или смена сети обрывает все соединения
(ошибка 1236), вместе с ними рвётся и оно, а asyncio второй раз его не заводит: прокси работает дальше, но команд
программы не слышит, «Остановить» ждёт впустую (автоотчёты 22.0.1.98 и 22.0.1.99, 2026-12-25).
"""

from __future__ import annotations

__all__ = ["is_wakeup_lost", "revive_wakeup"]

_MESSAGE = "Error on reading from the event loop self pipe"
_AGAIN_SECONDS = 1.0


def is_wakeup_lost(context: dict) -> bool:
    return str(context.get("message") or "") == _MESSAGE and isinstance(context.get("exception"), OSError)


def revive_wakeup(loop) -> bool:
    """Завести связь заново. Вызывается из самого цикла; False: не вышло, следующая попытка через секунду."""
    if loop.is_closed():
        return False
    try:
        if loop._ssock is not None:
            loop._close_self_pipe()
        loop._make_self_pipe()
    except OSError:
        loop.call_later(_AGAIN_SECONDS, revive_wakeup, loop)
        return False
    # сразу, а не через call_soon: если связь рвётся снова и снова, об этом придёт новая ошибка с паузой ниже
    loop.call_later(0, loop._loop_self_reading)
    return True
