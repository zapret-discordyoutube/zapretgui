"""Ждёт, пока закроется игра, защита которой не даёт открыть фильтры обхода (health.game_protection).

Отказ держится минутами, поэтому повторы раз в секунду его не лечат. Здесь фоновый поток раз в пять секунд спрашивает
Windows, откажет ли она ещё новому фильтру, и один раз зовёт ``on_ended``, когда отказа нет две проверки подряд: между
двумя матчами лаунчер иногда перезапускает службу защиты. Начать ждать достаточно того, что защита работает: зовут сюда
сразу после отказа.
"""

from __future__ import annotations

import threading
from collections.abc import Callable

from log.log import log

_PAUSE_S = 5.0
_QUIET_CHECKS = 2


class ProtectionWait:
    def __init__(self, on_ended: Callable[[], None], *, running: Callable[[], str] | None = None, pause: float = _PAUSE_S) -> None:
        self._on_ended = on_ended
        self._running = running
        self._pause = pause
        self._lock = threading.Lock()
        self._cancel: threading.Event | None = None

    def _protection(self, *, starting: bool = False) -> str:
        if self._running is not None:
            return self._running()
        from winws_runtime.health import game_protection

        return game_protection.suspected_protection() if starting else game_protection.refusing_protection()

    def waiting(self) -> bool:
        with self._lock:
            return self._cancel is not None

    def arm(self) -> bool:
        """Начать ждать; True — защита работает и ожидание идёт (новое или прежнее)."""
        protection = self._protection(starting=True)
        with self._lock:
            if self._cancel is not None:
                return True
            if not protection:
                return False
            cancel = self._cancel = threading.Event()
        log(f"Ждём, пока закроется игра с защитой {protection}", "INFO")
        threading.Thread(target=self._loop, args=(cancel, protection), name="game-protection-wait", daemon=True).start()
        return True

    def cancel(self) -> None:
        with self._lock:
            cancel, self._cancel = self._cancel, None
        if cancel is not None:
            cancel.set()

    def _loop(self, cancel: threading.Event, protection: str) -> None:
        quiet = 0
        while quiet < _QUIET_CHECKS:
            if cancel.wait(self._pause):
                return
            quiet = 0 if self._protection() else quiet + 1
        with self._lock:
            if self._cancel is not cancel:
                return
            self._cancel = None
        log(f"Защита {protection} больше не мешает: Windows снова принимает фильтры", "INFO")
        try:
            self._on_ended()
        except Exception as e:
            log(f"Не удалось продолжить после закрытия игры: {e}", "WARNING")


__all__ = ["ProtectionWait"]
