from __future__ import annotations

from PyQt6.QtCore import QThread, pyqtSignal

from log.log import log


class AppearanceInitialStateLoadWorker(QThread):
    """Загружает начальное состояние страницы оформления вне UI-потока."""

    loaded = pyqtSignal(int, object)
    failed = pyqtSignal(int, str)

    def __init__(self, request_id: int, *, load_page_initial_state, parent=None):
        super().__init__(parent)
        self._request_id = int(request_id)
        self._load_page_initial_state = load_page_initial_state

    def run(self) -> None:
        try:
            result = self._load_page_initial_state()
        except Exception as exc:
            log(f"AppearanceInitialStateLoadWorker: не удалось загрузить состояние: {exc}", "WARNING")
            self.failed.emit(self._request_id, str(exc))
            return
        self.loaded.emit(self._request_id, result)


class AppearanceSettingsSaveWorker(QThread):
    """Сохраняет настройки внешнего вида вне UI-потока."""

    completed = pyqtSignal(int, str, object, object)
    failed = pyqtSignal(int, str, str, object)

    def __init__(
        self,
        request_id: int,
        *,
        action: str,
        value=None,
        context_extra: dict | None = None,
        save,
        parent=None,
    ):
        super().__init__(parent)
        self._request_id = int(request_id)
        self._action = str(action or "").strip()
        self._value = value
        self._context_extra = dict(context_extra or {})
        self._save = save

    def run(self) -> None:
        context = {"value": self._value}
        context.update(self._context_extra)
        try:
            result = self._save(self._action, self._value)
        except Exception as exc:
            log(f"AppearanceSettingsSaveWorker: не удалось сохранить {self._action}: {exc}", "WARNING")
            self.failed.emit(self._request_id, self._action, str(exc), context)
            return
        self.completed.emit(self._request_id, self._action, result, context)


class AppearancePremiumResetWorker(QThread):
    """Сбрасывает Premium-фон и эффекты в настройках вне UI-потока."""

    completed = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, *, reset_premium_appearance, parent=None):
        super().__init__(parent)
        self._reset_premium_appearance = reset_premium_appearance

    def run(self) -> None:
        try:
            result = self._reset_premium_appearance()
        except Exception as exc:
            log(f"AppearancePremiumResetWorker: не удалось сбросить Premium-оформление: {exc}", "WARNING")
            self.failed.emit(str(exc))
            return
        self.completed.emit(result)


class AppearanceRknBackgroundOptionsLoadWorker(QThread):
    """Загружает список RKN-фонов вне UI-потока."""

    loaded = pyqtSignal(int, object)
    failed = pyqtSignal(int, str)

    def __init__(self, request_id: int, *, load_rkn_background, get_rkn_background_options, parent=None):
        super().__init__(parent)
        self._request_id = int(request_id)
        self._load_rkn_background = load_rkn_background
        self._get_rkn_background_options = get_rkn_background_options

    def run(self) -> None:
        try:
            result = {
                "saved_value": self._load_rkn_background().value,
                "options": tuple(self._get_rkn_background_options()),
            }
        except Exception as exc:
            log(f"AppearanceRknBackgroundOptionsLoadWorker: не удалось загрузить RKN-фоны: {exc}", "WARNING")
            self.failed.emit(self._request_id, str(exc))
            return
        self.loaded.emit(self._request_id, result)


class AppearanceWindowsAccentLoadWorker(QThread):
    """Читает системный акцент Windows вне UI-потока."""

    loaded = pyqtSignal(int, object)
    failed = pyqtSignal(int, str)

    def __init__(self, request_id: int, *, load_windows_system_accent, parent=None):
        super().__init__(parent)
        self._request_id = int(request_id)
        self._load_windows_system_accent = load_windows_system_accent

    def run(self) -> None:
        try:
            result = self._load_windows_system_accent()
        except Exception as exc:
            log(f"AppearanceWindowsAccentLoadWorker: не удалось загрузить системный акцент: {exc}", "WARNING")
            self.failed.emit(self._request_id, str(exc))
            return
        self.loaded.emit(self._request_id, result)
