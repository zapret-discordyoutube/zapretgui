"""Фоновые вызовы для страниц оркестратора: работа с базой и движком не идёт в потоке окна.

Один Background на вид вызова: новый вызов делает старый результат устаревшим (страница
получает только свежий ответ). Старт проходит через общий гейт фоновых воркеров программы.
"""

from __future__ import annotations

from typing import Callable

from PyQt6.QtCore import QThread, pyqtSignal

from log.log import log
from core.background.one_shot_worker_runtime import OneShotWorkerRuntime


class CallWorker(QThread):
    loaded = pyqtSignal(int, object)
    failed = pyqtSignal(int, str)

    def __init__(self, request_id: int, fn: Callable[[], object], parent=None):
        super().__init__(parent)
        self._request_id = int(request_id)
        self._fn = fn

    def run(self) -> None:
        try:
            result = self._fn()
        except Exception as exc:  # noqa: BLE001 — the page shows the error, the app keeps running
            log(f"Оркестратор: фоновая операция не удалась: {exc}", "ERROR")
            self.failed.emit(self._request_id, str(exc))
            return
        self.loaded.emit(self._request_id, result)


class Background:
    def __init__(self) -> None:
        self._runtime = OneShotWorkerRuntime()
        self._closed = False

    def run(self, fn: Callable[[], object], on_done: Callable[[object], None], on_error: Callable[[str], None] | None = None) -> None:
        if self._closed:
            return

        def loaded(request_id: int, result: object) -> None:
            if not self._closed and request_id == self._runtime.request_id:
                on_done(result)

        def failed(request_id: int, error: str) -> None:
            if not self._closed and request_id == self._runtime.request_id and on_error is not None:
                on_error(error)

        self._runtime.start_qthread_worker(
            worker_factory=lambda request_id: CallWorker(request_id, fn),
            on_loaded=loaded,
            on_failed=failed,
        )

    def close(self) -> None:
        self._closed = True
