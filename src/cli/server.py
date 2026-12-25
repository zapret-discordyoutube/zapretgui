"""Listens for commands while the program runs. Each connection has its own short thread: a long ``start`` does not hold ``status``."""

from __future__ import annotations

import threading
import time

from cli.dispatcher import Dispatcher
from cli.model import EXIT_USAGE
from cli.protocol import ProtocolError, encode_reply, read_request
from log.log import log

MAX_CLIENTS = 16
ACCEPT_FAILURES_MAX = 5


class CommandServer:
    def __init__(self, channel, dispatcher: Dispatcher) -> None:
        self._channel = channel
        self._dispatcher = dispatcher
        self._slots = threading.BoundedSemaphore(MAX_CLIENTS)
        self._thread: threading.Thread | None = None

    def start(self) -> bool:
        """False: the system did not give the channel; the program works on without commands."""
        try:
            problem = self._channel.open()
        except Exception as exc:  # noqa: BLE001 - the start of the program goes on right after this
            problem = f"{type(exc).__name__}: {exc}"
        if problem:
            log(f"Команды программы (zapret-cli) недоступны: {problem}", "WARNING")
            return False
        self._thread = threading.Thread(target=self._listen, daemon=True, name="cli-server")
        self._thread.start()
        log("Команды программы (zapret-cli) принимаются", "INFO")
        return True

    def _listen(self) -> None:
        failures = 0
        while failures < ACCEPT_FAILURES_MAX:
            try:
                connection = self._channel.accept()
            except OSError as exc:
                failures += 1
                log(f"Приём команд прервался ({failures} из {ACCEPT_FAILURES_MAX}): {exc}", "INFO")
                time.sleep(0.2 * failures)
                continue
            if connection is None:
                return  # closed on purpose
            failures = 0
            self._slots.acquire()
            threading.Thread(target=self._serve, args=(connection,), daemon=True, name="cli-command").start()
        log("Команды программы (zapret-cli) больше не принимаются: канал не отвечает", "WARNING")

    def _serve(self, connection) -> None:
        try:
            try:
                args = read_request(connection)
            except ProtocolError as exc:
                connection.send(encode_reply(EXIT_USAGE, f"Непонятный запрос: {exc}"))
                return
            code, text = self._dispatcher.execute(args)
            connection.send(encode_reply(code, text))
        except OSError as exc:
            log(f"Ответ на команду не доставлен, клиент ушёл: {exc}", "INFO")
        finally:
            connection.close()
            self._slots.release()

    def stop(self) -> None:
        self._channel.close()


__all__ = ["CommandServer"]
