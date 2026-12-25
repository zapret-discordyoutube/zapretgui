from __future__ import annotations

from collections.abc import Callable

from PyQt6.QtCore import QThread, pyqtSignal

from log.log import log


class DpiSettingsWorker(QThread):
    completed = pyqtSignal(int, str, object)
    failed = pyqtSignal(int, str, str)

    def __init__(
        self,
        request_id: int,
        *,
        action: str,
        run_action: Callable[[], dict],
        parent=None,
    ):
        super().__init__(parent)
        self._request_id = int(request_id)
        self._action = str(action or "").strip()
        self._run_action = run_action

    def run(self) -> None:
        try:
            result = self._run_action()
        except Exception as exc:
            log(f"DpiSettingsWorker: не удалось выполнить {self._action}: {exc}", "WARNING")
            self.failed.emit(self._request_id, self._action, str(exc))
            return
        self.completed.emit(self._request_id, self._action, result)
