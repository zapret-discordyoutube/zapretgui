from __future__ import annotations

from PyQt6.QtCore import QEvent, QObject, QTimer

from log.log import log

from main.window_native_commands import handle_minimize_request
from platforms import current as current_platform
from main.runtime_state import (
    log_startup_metric as emit_startup_metric,
    startup_elapsed_ms,
)
from ui.frame_clock import frame_clock
from utils.hidden_errors import hidden_error


def _is_system_show_event(event) -> bool:
    """Показ по команде Windows (окно развернули из панели задач), а не наш show().

    Такое окно Windows выводит сама, с его прежней картинкой; прятать его
    нельзя — Qt может не перерисовать окно, и оно пропало бы до запасного срока.
    """
    try:
        return bool(event.spontaneous())
    except Exception:
        hidden_error()
        return False


class _FirstPaintProbe(QObject):
    """Один раз отмечает в журнале первое рисование окна.

    StartupTTFF — это только событие показа: окно уже «показано», но рисует
    его Qt позже, когда дойдёт очередь событий (ui.window_first_frame).
    """

    def eventFilter(self, watched, event):  # noqa: N802 (Qt override)
        if event.type() == QEvent.Type.Paint:
            watched.removeEventFilter(self)
            emit_startup_metric("StartupFirstPaint", "first paint")
        return False


_NATIVE_EVENT_ERRORS_SEEN: set[str] = set()


def _note_native_event_error(error: Exception) -> None:
    """Один раз за сеанс на каждый вид ошибки: сообщений окна сотни в секунду."""
    kind = f"{type(error).__name__}: {error}"
    if kind in _NATIVE_EVENT_ERRORS_SEEN:
        return
    _NATIVE_EVENT_ERRORS_SEEN.add(kind)
    log(f"Системное сообщение окна не разобрано ({kind}): Qt обработает его сам", "WARNING")


class WindowLifecycleMixin:
    def _get_window_geometry_runtime(self):
        return getattr(self, "window_geometry_runtime", None)

    def _get_visual_state(self):
        return getattr(self, "visual_state", None)

    def _get_startup_state(self):
        return getattr(self, "startup_state", None)

    def _get_window_notification_center(self):
        return getattr(self, "window_notification_center", None)

    def _get_holiday_effects(self):
        visual_state = self._get_visual_state()
        return None if visual_state is None else getattr(visual_state, "holiday_effects", None)

    def _holiday_animation_allowed(self) -> bool:
        try:
            return (
                bool(self.isVisible())
                and not bool(self.isMinimized())
                and bool(self.isActiveWindow())
            )
        except Exception:
            hidden_error()
            return False

    def _sync_holiday_animation_activity(self, *, force_inactive: bool = False) -> None:
        effects = self._get_holiday_effects()
        if effects is None:
            return

        setter = getattr(effects, "set_animation_active", None)
        if not callable(setter):
            return

        setter(False if force_inactive else self._holiday_animation_allowed())

    def _require_application_lifecycle(self):
        lifecycle = getattr(self, "application_lifecycle", None)
        if lifecycle is None:
            raise RuntimeError("ApplicationLifecycle ещё не подключён к окну")
        return lifecycle

    def closeEvent(self, event):
        """Обрабатывает событие закрытия окна."""
        close_flow = getattr(self, "window_close_flow", None)
        if close_flow is not None and not close_flow.should_continue_final_close(event):
            return

        close_state = getattr(self, "close_state", None)
        if close_state is not None:
            close_state.is_exiting = True
        lifecycle = getattr(self, "application_lifecycle", None)
        if lifecycle is not None:
            lifecycle.run_final_close_cleanup()

        super().closeEvent(event)

    def release_input_interaction_states(self) -> None:
        try:
            self.unsetCursor()
        except Exception:
            hidden_error()

    def request_exit(self, stop_dpi: bool, farewell: bool = True) -> None:
        """Общий вход для tray и adapter-слоя.

        farewell=False — выход не по команде человека (установка обновления):
        прощальный экран не показывается.
        """
        self._require_application_lifecycle().request_exit(
            stop_dpi=bool(stop_dpi),
            farewell=bool(farewell),
        )

    def exit_keep_dpi(self) -> None:
        """Полный выход из GUI без остановки DPI."""
        self._require_application_lifecycle().exit_keep_dpi()

    def exit_stop_dpi(self) -> None:
        """Полный выход из GUI с остановкой DPI."""
        self._require_application_lifecycle().exit_stop_dpi()

    def exit_for_windows_session_end(self) -> None:
        """Быстрый выход, когда Windows завершает сеанс пользователя."""
        self._require_application_lifecycle().exit_for_windows_session_end()

    def close_to_tray(self) -> bool:
        """Скрывает окно в трей (без выхода из GUI)."""
        self._note_away_intent()
        return self._require_application_lifecycle().close_to_tray()

    def _minimize_to_tray_enabled(self) -> bool:
        close_flow = getattr(self, "window_close_flow", None)
        provider = getattr(close_flow, "minimize_to_tray_enabled", None)
        if not callable(provider):
            return False
        return bool(provider())

    def nativeEvent(self, event_type, message):  # noqa: N802 (Qt override)
        # Системные сообщения окна разбирает платформа (Windows: перенос файлов, «свернуть», экран);
        # True — сообщение обработано полностью и Qt его не трогает.
        if current_platform().desktop.handle_native_event(self, message):
            return (True, 0)
        try:
            handled, result = super().nativeEvent(event_type, message)
        except Exception as e:
            # библиотека рамки окна спрашивает у Windows позицию курсора (GetCursorPos) на каждое сообщение;
            # пока открыт защищённый рабочий стол (запрос UAC, экран блокировки), Windows отвечает «Отказано
            # в доступе», и это вылетало необработанным исключением (автоотчёты 2026-12-21). Сообщение
            # остаётся Qt: он обработает его сам.
            _note_native_event_error(e)
            return (False, 0)
        # QWidget.nativeEvent отдаёт (False, None) там, где окно не знает системных сообщений (Linux/X11):
        # None вместо числа PyQt при разборе ответа в C++ роняет процесс (segfault в assign_qintptr).
        return (bool(handled), 0 if result is None else result)

    def _note_away_intent(self) -> None:
        """Окно сейчас уйдёт в фон: запомнить «горячую» память, пока Windows её не сжала."""
        presence = getattr(self, "_window_presence", None)
        if presence is None:
            return
        try:
            presence.away_intent()
        except Exception as e:
            log(f"Не удалось подготовить окно к уходу в фон: {e}", "DEBUG")

    def _note_return_intent(self) -> None:
        """Окно сейчас вернут из фона: пусть память подтягивается до того, как Qt начнёт рисовать."""
        presence = getattr(self, "_window_presence", None)
        if presence is None:
            return
        try:
            presence.return_intent()
        except Exception as e:
            log(f"Не удалось подготовить окно к возврату из фона: {e}", "DEBUG")

    def showMinimized(self) -> None:  # noqa: N802 (Qt override)
        self._note_away_intent()
        if handle_minimize_request(
            self,
            minimize_to_tray_enabled=self._minimize_to_tray_enabled,
        ):
            return
        super().showMinimized()

    def _note_window_presence(self) -> None:
        """Отмечает, видно ли окно: это читают фоновые потоки, не трогая Qt."""
        try:
            shown = bool(self.isVisible()) and not bool(self.isMinimized())
        except Exception:
            hidden_error()
            return
        try:
            from core.runtime.presence import note_window_shown

            note_window_shown(shown)
        except Exception:
            hidden_error()
        try:
            # таймеры экрана и анимации идут по тому, что человек видит (ui.ui_activity)
            from ui.ui_activity import ui_activity

            ui_activity().note_window(shown)
        except Exception:
            hidden_error()

    def changeEvent(self, event):
        event_type = event.type()

        if event_type == QEvent.Type.ActivationChange:
            try:
                if not self.isActiveWindow():
                    self.release_input_interaction_states()
                else:
                    # Окно активировали — экран точно видят: снимаем паузу
                    # анимаций, даже если уведомление Windows потерялось.
                    frame_clock().resume_all()
                self._sync_holiday_animation_activity()
            except Exception as e:
                log(f"Не удалось сбросить состояние ввода при смене активности окна: {e}", "DEBUG")

        if event_type == QEvent.Type.WindowStateChange:
            self._note_window_presence()
            geometry_runtime = self._get_window_geometry_runtime()
            if geometry_runtime is not None:
                geometry_runtime.on_window_state_change()

            try:
                effects = self._get_holiday_effects()
                if effects is not None:
                    self._sync_holiday_animation_activity()
                    QTimer.singleShot(0, effects.sync_geometry)
            except Exception as e:
                log(f"Не удалось синхронизировать визуальные эффекты при смене состояния окна: {e}", "DEBUG")

        super().changeEvent(event)

    def hideEvent(self, event):
        self._note_window_presence()
        try:
            self.release_input_interaction_states()
        except Exception as e:
            log(f"Не удалось сбросить состояние ввода при скрытии окна: {e}", "DEBUG")
        try:
            self._sync_holiday_animation_activity(force_inactive=True)
        except Exception as e:
            log(f"Не удалось остановить визуальные эффекты при скрытии окна: {e}", "DEBUG")
        super().hideEvent(event)

    def moveEvent(self, event):
        super().moveEvent(event)
        geometry_runtime = self._get_window_geometry_runtime()
        if geometry_runtime is not None:
            geometry_runtime.on_geometry_changed()

    def resizeEvent(self, event):
        """Обновляем геометрию при изменении размера окна."""
        super().resizeEvent(event)
        try:
            sync_titlebar_search_width(self)
        except Exception as e:
            log(f"Не удалось синхронизировать ширину поиска в заголовке: {e}", "DEBUG")
        try:
            reapply_sidebar_intent_on_resize(self)
        except Exception as e:
            log(f"Не удалось восстановить развёрнутый сайдбар после ресайза: {e}", "DEBUG")
        geometry_runtime = self._get_window_geometry_runtime()
        if geometry_runtime is not None:
            geometry_runtime.on_geometry_changed()
        try:
            visual_state = self._get_visual_state()
            effects = None if visual_state is None else visual_state.holiday_effects
            if effects is not None:
                effects.sync_geometry()
        except Exception as e:
            log(f"Не удалось синхронизировать визуальные эффекты при изменении размера окна: {e}", "DEBUG")

    def showEvent(self, event):
        """Показ окна: при запуске и при возврате из трея."""
        super().showEvent(event)
        self._note_window_presence()

        startup_state = self._get_startup_state()
        if startup_state is not None and not startup_state.ttff_logged:
            startup_state.ttff_logged = True
            startup_state.ttff_ms = startup_elapsed_ms()
            emit_startup_metric("StartupTTFF", "first showEvent")
            self._first_paint_probe = _FirstPaintProbe()
            self.installEventFilter(self._first_paint_probe)

        if not _is_system_show_event(event):
            # Наш show() (запуск, значок в трее): событие приходит до вывода
            # окна на экран. Прячем окно от экрана до отрисовки, иначе Windows
            # покажет его пустым и белым — скрытое окно Qt рисует заново целиком.
            current_platform().desktop.cloak_until_painted(self)

        geometry_runtime = self._get_window_geometry_runtime()
        if geometry_runtime is not None:
            geometry_runtime.apply_saved_maximized_state_if_needed()
            QTimer.singleShot(350, geometry_runtime.enable_persistence)

        QTimer.singleShot(0, self._refresh_titlebar_layout_after_show)
        QTimer.singleShot(120, self._refresh_titlebar_layout_after_show)

        try:
            effects = self._get_holiday_effects()
            if effects is not None:
                effects.sync_geometry()
                QTimer.singleShot(0, effects.sync_geometry)
                self._sync_holiday_animation_activity()
        except Exception as e:
            log(f"Не удалось синхронизировать визуальные эффекты при показе окна: {e}", "DEBUG")

        notification_center = self._get_window_notification_center()
        if notification_center is not None:
            notification_center.schedule_startup_notification_queue(0)

    def _refresh_titlebar_layout_after_show(self) -> None:
        try:
            refresh_titlebar_layout(self)
        except Exception as e:
            log(f"Не удалось обновить верхнюю панель после показа окна: {e}", "DEBUG")


def sync_titlebar_search_width(window) -> None:
    from ui.window_adapter import sync_titlebar_search_width as _sync_titlebar_search_width

    _sync_titlebar_search_width(window)


def reapply_sidebar_intent_on_resize(window) -> None:
    from ui.navigation.sidebar_builder import (
        reapply_sidebar_intent_on_resize as _reapply_sidebar_intent_on_resize,
    )

    _reapply_sidebar_intent_on_resize(window)


def refresh_titlebar_layout(window) -> None:
    from ui.window_adapter import refresh_titlebar_layout as _refresh_titlebar_layout

    _refresh_titlebar_layout(window)
