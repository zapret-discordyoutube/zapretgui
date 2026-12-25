"""Windows оборвала внутреннюю связь цикла прокси: он должен снова слышать программу (автоотчёты 2026-12-25)."""

import asyncio

from telegram_proxy import _install_loop_exception_handler
from telegram_proxy.loop_wakeup import revive_wakeup


class Loop:
    def __init__(self, *, fails=0):
        self._ssock, self.log, self.later, self.handler, self.fails = object(), [], [], None, fails

    def is_closed(self):
        return False

    def set_exception_handler(self, handler):
        self.handler = handler

    def default_exception_handler(self, context):
        self.log.append("default")

    def _close_self_pipe(self):
        self._ssock = None
        self.log.append("close")

    def _make_self_pipe(self):
        if self.fails:
            self.fails -= 1
            raise OSError(1236, "aborted")
        self._ssock = object()
        self.log.append("make")

    def _loop_self_reading(self):
        self.log.append("read")

    def call_later(self, delay, callback, *args):
        self.later.append((delay, callback, args))


def _lost(error=None):
    return {"message": "Error on reading from the event loop self pipe", "exception": error or ConnectionAbortedError(1236, "aborted")}


def test_the_broken_wakeup_is_made_anew_without_a_red_notice():
    loop, lines = Loop(), []
    _install_loop_exception_handler(loop, on_log=lines.append)
    loop.handler(loop, _lost())
    assert loop.log == ["close", "make"] and [(d, c.__name__) for d, c, _a in loop.later] == [(0, "_loop_self_reading")]
    assert len(lines) == 1 and "связь заведена заново" in lines[0]


def test_it_tries_again_while_windows_refuses():
    loop, lines = Loop(fails=1), []
    _install_loop_exception_handler(loop, on_log=lines.append)
    loop.handler(loop, _lost())
    (delay, callback, args), = loop.later
    assert delay == 1.0 and "пробуем через секунду" in lines[0]
    loop.later.clear()
    assert callback(*args) is True and loop.log == ["close", "make"] and loop.later[0][0] == 0


def test_other_errors_go_the_usual_way():
    loop = Loop()
    _install_loop_exception_handler(loop)
    loop.handler(loop, _lost(ValueError("x")))
    loop.handler(loop, {"message": "something else", "exception": OSError(1236, "x")})
    assert loop.log == ["default", "default"]


def test_asyncio_still_has_the_parts_we_use():
    from asyncio import proactor_events

    base = proactor_events.BaseProactorEventLoop
    assert all(hasattr(base, name) for name in ("_make_self_pipe", "_close_self_pipe", "_loop_self_reading"))
    loop = asyncio.new_event_loop()
    loop.close()
    assert revive_wakeup(loop) is False
