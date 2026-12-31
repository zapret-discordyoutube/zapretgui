from __future__ import annotations

from PyQt6.QtCore import QObject, Qt
from PyQt6.QtWidgets import QApplication, QComboBox

from utils.qt_signal_links import disconnect_link
from utils.hidden_errors import hidden_error


class GlobalComboPopupCloser(QObject):
    """Закрывает открытые выпадающие списки, когда программа теряет активность.

    Слушает один сигнал приложения. Раньше это был перехватчик событий на
    всё приложение: ради одного события «программа стала неактивной» через
    функцию на Python проходило каждое событие каждого объекта — тысячи на
    одно открытие страницы.
    """

    def __init__(self, app: QApplication):
        super().__init__(app)
        self._app = app
        self._cleanup_in_progress = False
        self._state_link = app.applicationStateChanged.connect(self._on_application_state_changed)

    def _on_application_state_changed(self, state) -> None:
        if self._cleanup_in_progress:
            return
        if state != Qt.ApplicationState.ApplicationActive:
            self.close_all_popups()

    def close_all_popups(self) -> None:
        try:
            widgets = list(self._app.allWidgets())
        except Exception:
            hidden_error()
            widgets = []

        for widget in widgets:
            if widget is None:
                continue
            try:
                if hasattr(widget, "_closeComboMenu"):
                    widget._closeComboMenu()
                    continue
            except Exception:
                hidden_error()

            try:
                if isinstance(widget, QComboBox):
                    widget.hidePopup()
            except Exception:
                hidden_error()

    def cleanup(self) -> None:
        if self._cleanup_in_progress:
            return
        self._cleanup_in_progress = True
        app = self._app
        self._app = None
        if app is None:
            return
        link, self._state_link = self._state_link, None
        disconnect_link(link)
        try:
            if getattr(app, "_zapret_global_combo_popup_closer", None) is self:
                setattr(app, "_zapret_global_combo_popup_closer", None)
        except Exception:
            hidden_error()


def install_global_combo_popup_closer(app: QApplication | None = None) -> GlobalComboPopupCloser | None:
    try:
        qapp = app or QApplication.instance()
    except Exception:
        hidden_error()
        qapp = None
    if qapp is None:
        return None

    existing = getattr(qapp, "_zapret_global_combo_popup_closer", None)
    if isinstance(existing, GlobalComboPopupCloser):
        return existing

    closer = GlobalComboPopupCloser(qapp)
    setattr(qapp, "_zapret_global_combo_popup_closer", closer)
    return closer
