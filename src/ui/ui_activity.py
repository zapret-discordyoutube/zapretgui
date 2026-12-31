"""Сколько окна сейчас видит человек — одно место на всю программу, и таймер, который это учитывает.

Владелец 2026-12-19: окно Zapret стояло открытым позади других окон, а его главный поток тратил четверть ядра:
лента событий, статус и анимации оркестратора перестраивались каждую секунду для окна, которого никто не видел.
Пауза была только на заблокированном сеансе и выключенном дисплее (``frame_clock`` через screen_presence), а
окно, закрытое другими, программа считала «на виду».

Состояния:
- ACTIVE — окно программы активно (на нём фокус): всё идёт с полной частотой;
- BACKGROUND — окно открыто, но человек работает в другой программе: данные обновляются редко, анимации стоят;
- AWAY — окно свёрнуто, скрыто в трей или ещё не показывалось: стоит всё.

``LiveTimer`` — замена QTimer с тем же устройством (``timeout``, ``start``, ``stop``, ``isActive``,
``setInterval``): полная частота в ACTIVE, ``background_ms`` в BACKGROUND (None — стоит, так для анимаций) и
остановка в AWAY. Когда окно снова активно, таймер даёт один такт сразу, чтобы данные на экране не ждали
следующего срабатывания.
"""

from __future__ import annotations

from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal
from utils.hidden_errors import hidden_error

ACTIVE = "active"
BACKGROUND = "background"
AWAY = "away"

_ATTR = "_zapret_ui_activity"
_FRAME_PAUSE_REASON = "window-not-active"


def _decide(*, shown: bool | None, app_active: bool) -> str:
    """Чистое решение (проверяется тестами): показ окна и активность приложения. None — главное окно о себе ещё не
    сообщало (запуск, отдельный виджет): ничего не тормозится, пока состояние не известно."""
    if shown is None:
        return ACTIVE
    if not shown:
        return AWAY
    return ACTIVE if app_active else BACKGROUND


class UiActivity(QObject):
    """Состояние на всё приложение; меняется по событиям Qt, без опроса."""

    changed = pyqtSignal(str)

    def __init__(self, app=None) -> None:
        super().__init__(app)
        self._shown: bool | None = None
        self._state = ACTIVE
        if app is not None and hasattr(app, "applicationStateChanged"):
            app.applicationStateChanged.connect(lambda *_: self.refresh())
        self.refresh()

    def state(self) -> str:
        return self._state

    def note_window(self, shown: bool) -> None:
        """Окно показано или ушло (свёрнуто, в трей): зовёт жизненный цикл окна."""
        self._shown = bool(shown)
        self.refresh()

    def refresh(self) -> None:
        from PyQt6.QtWidgets import QApplication

        app = QApplication.instance()
        app_active = bool(app is not None and app.applicationState() == Qt.ApplicationState.ApplicationActive)
        state = _decide(shown=self._shown, app_active=app_active)
        if state == self._state:
            return
        self._state = state
        try:
            from ui.frame_clock import frame_clock

            # анимации живут, только пока на окно смотрят
            frame_clock().set_paused(_FRAME_PAUSE_REASON, state != ACTIVE)
        except Exception:
            hidden_error()
        self.changed.emit(state)


def ui_activity() -> UiActivity:
    """Общее состояние (создаётся при первом обращении)."""
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance()
    activity = getattr(app, _ATTR, None) if app is not None else None
    if activity is None:
        activity = UiActivity(app)
        if app is not None:
            setattr(app, _ATTR, activity)
    return activity


class LiveTimer(QObject):
    """QTimer для того, что видно только на экране: частота по состоянию окна (см. модуль)."""

    timeout = pyqtSignal()

    def __init__(self, parent: QObject | None = None, *, background_ms: int | None = None, catch_up: bool = True) -> None:
        super().__init__(parent)
        self._interval = 0
        self._background_ms = background_ms
        self._catch_up = catch_up
        self._wanted = False
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.timeout.emit)
        self._activity = ui_activity()
        self._activity.changed.connect(self._on_state)
        self.destroyed.connect(self._forget)

    def _forget(self, *_args) -> None:
        self._wanted = False

    # ---- как у QTimer ----
    def setInterval(self, interval_ms: int) -> None:  # noqa: N802
        self._interval = max(0, int(interval_ms))
        if self._wanted:
            self._apply(self._activity.state(), fire=False)

    def interval(self) -> int:
        return self._interval

    def setTimerType(self, timer_type) -> None:  # noqa: N802
        self._timer.setTimerType(timer_type)

    def timerType(self):  # noqa: N802
        return self._timer.timerType()

    def start(self, interval_ms: int | None = None) -> None:
        if interval_ms is not None:
            self._interval = max(0, int(interval_ms))
        self._wanted = True
        self._apply(self._activity.state(), fire=False)

    def stop(self) -> None:
        self._wanted = False
        self._timer.stop()

    def isActive(self) -> bool:  # noqa: N802
        return self._wanted

    def running_ms(self) -> int | None:
        """Интервал, с которым таймер идёт сейчас (None — стоит): для тестов и журнала."""
        return self._timer.interval() if self._timer.isActive() else None

    # ---- внутреннее ----
    def _on_state(self, state: str) -> None:
        if not self._wanted:
            return
        try:
            self._apply(state, fire=self._catch_up and state == ACTIVE)
        except RuntimeError:
            # the owner widget is gone (its child timer with it): this timer is done
            self._wanted = False

    def _apply(self, state: str, *, fire: bool) -> None:
        if state == ACTIVE:
            ms = self._interval
        elif state == BACKGROUND and self._background_ms is not None:
            ms = max(self._interval, int(self._background_ms))
        else:
            self._timer.stop()
            return
        if not self._timer.isActive() or self._timer.interval() != ms:
            self._timer.start(ms)
        if fire:
            QTimer.singleShot(0, self.timeout.emit)
