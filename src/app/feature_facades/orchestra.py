from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from utils.hidden_errors import hidden_error


@dataclass(slots=True, init=False)
class OrchestraFeature:
    """Оркестратор для остальной программы: один runner на процесс и служба для страниц."""

    runner: Any = None
    _service: Any = field(default=None, repr=False, compare=False)

    def __init__(self, runner: Any = None) -> None:
        self.runner = runner
        self._service = None

    def ensure_runner(self):
        if self.runner is None:
            from orchestra.orchestra_runner import OrchestraRunner

            self.runner = OrchestraRunner()
        return self.runner

    def service(self):
        """orchestra.control.OrchestraService над тем же runner-ом."""
        if self._service is None or self._service.runner is not self.ensure_runner():
            from orchestra.control import OrchestraService

            self._service = OrchestraService(self.ensure_runner())
        return self._service

    def is_running(self) -> bool:
        runner = self.runner
        if runner is None:
            return False
        try:
            return bool(runner.is_running())
        except Exception:
            hidden_error()
            return False

    def stop_runner(self) -> bool:
        runner = self.runner
        if runner is None:
            return True
        try:
            # stop() сообщает, подтверждён ли выход процесса: результат нельзя
            # заменять на «успех».
            return bool(runner.stop())
        except Exception:
            hidden_error()
            return False


def build_orchestra_feature() -> OrchestraFeature:
    return OrchestraFeature()
