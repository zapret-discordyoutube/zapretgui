"""Фоновая работа страницы «Программы»: прочитать и записать общее правило пресета.

Правило читается и пишется через файл пресета, поэтому вне потока окна (правило проекта: окно не
ждёт файлов). Поток только вызывает готовое действие сервиса и отдаёт результат сигналом.
"""

from __future__ import annotations

from PyQt6.QtCore import QThread, pyqtSignal

from log.log import log


class PresetProgramRuleWorker(QThread):
    done = pyqtSignal(int, object)
    failed = pyqtSignal(int, str)

    def __init__(self, request_id: int, action, parent=None) -> None:
        super().__init__(parent)
        self._request_id = int(request_id)
        self._action = action

    def run(self) -> None:
        try:
            result = self._action()
        except Exception as exc:
            log(f"PresetProgramRuleWorker: правило программ не прочитано или не записано: {exc}", "ERROR")
            self.failed.emit(self._request_id, str(exc))
            return
        self.done.emit(self._request_id, result)


__all__ = ["PresetProgramRuleWorker"]
