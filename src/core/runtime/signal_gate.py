"""Дверь между потоками проверки и объектом Qt, который ждёт от них вестей.

Потоки пула могут пережить того, кто их запустил: «Стоп» закрывает пул, не
дожидаясь начатых запросов. Объект Qt к этому времени уже удалён, а PyQt хранит
в ``signal.emit`` голый указатель на него — такой вызов роняет всю программу
(access violation), и ``try/except`` её не спасает. Так падал BlockCheck, когда
проверку остановили и тут же начали снова (отчёт ZAP-A63C-5760-7A6D).

Поэтому сигнал отдаётся в чужие потоки только через дверь, а владелец закрывает
её, пока он ещё жив. Проверка «открыто» и сама отправка идут под одним замком:
после ``close()`` ни одного вызова уже нет и не будет.
"""

from __future__ import annotations

import threading
from collections.abc import Callable

__all__ = ["SignalGate"]


class SignalGate:
    def __init__(self, on_late: Callable[[], None] | None = None) -> None:
        # Повторный вход: получатель в том же потоке может сам что-то сообщить.
        self._lock = threading.RLock()
        self._open = True
        self._on_late = on_late

    def wrap(self, send: Callable[..., object]) -> Callable[..., None]:
        """Тот же вызов, но после ``close()`` он ничего не делает."""

        def through(*args) -> None:
            with self._lock:
                if self._open:
                    send(*args)
                    return
                on_late, self._on_late = self._on_late, None
            # О первом опоздавшем сообщаем один раз: по этой строке в журнале видно, что потоки пережили проверку.
            if on_late is not None:
                on_late()

        return through

    def close(self) -> None:
        with self._lock:
            self._open = False
