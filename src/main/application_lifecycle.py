from __future__ import annotations

import time

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication

from log.log import log
from utils.hidden_errors import hidden_error


# После подбора Zapret запускается в фоне: выход ждёт его не дольше этого.
DPI_RESTORE_WAIT_SECONDS = 30.0
DPI_RESTORE_POLL_MS = 250


class _ImmediateExit:
    """Выход без прощального экрана: «дальше» вызывается сразу."""

    def finish(self, on_done) -> None:
        on_done()


class ApplicationLifecycle:
    """Исполняет выход из приложения; окно только передаёт сюда событие."""

    def __init__(
        self,
        *,
        window_port,
        close_state,
        runtime_feature,
        premium_feature,
        telegram_proxy_feature,
        tray_feature,
    ) -> None:
        self._window_port = window_port
        self._close_state = close_state
        self._runtime_feature = runtime_feature
        self._premium_feature = premium_feature
        self._telegram_proxy_feature = telegram_proxy_feature
        self._tray_feature = tray_feature

    def request_exit(self, *, stop_dpi: bool, farewell: bool = True) -> None:
        if stop_dpi:
            self.exit_stop_dpi(farewell=farewell)
        else:
            self.exit_keep_dpi(farewell=farewell)

    def exit_keep_dpi(self, *, farewell: bool = True) -> None:
        """Выход без остановки DPI.

        farewell=False — выход не по команде человека (программа закрывается,
        чтобы поставить обновление): прощальный экран не показывается.
        """
        exit_screen = self._begin_exit_screen(farewell, stop_dpi=False)
        self._prepare_full_exit(stop_dpi=False)
        log("Запрошен выход: выйти без остановки DPI", "INFO")
        leave = lambda: exit_screen.finish(self._quit_application)  # noqa: E731
        if farewell:
            # Выход по просьбе человека: если идёт подбор стратегии, он выключил
            # Zapret на время замеров — вернуть его до выхода. Выход ради
            # установки обновления (farewell=False) Zapret не запускает.
            self._restore_dpi_after_scan_then(leave)
        else:
            leave()

    def _restore_dpi_after_scan_then(self, leave) -> None:
        try:
            waiting = bool(
                self._window_port.finish_strategy_scan_before_exit(
                    lambda restored: self._wait_dpi_running_then(restored, leave)
                )
            )
        except Exception as e:
            log(f"Подбор стратегии перед выходом не остановлен: {e}", "WARNING")
            waiting = False
        if not waiting:
            leave()

    def _wait_dpi_running_then(self, restored: bool, leave, *, deadline: float | None = None) -> None:
        """Ждёт, пока вернувшийся после подбора Zapret правда запустится, и выходит."""
        if not restored:
            leave()
            return
        now = time.monotonic()
        if deadline is None:
            deadline = now + DPI_RESTORE_WAIT_SECONDS
        if self._is_bypass_running():
            leave()
            return
        if now >= deadline:
            log("Zapret не успел запуститься после подбора перед выходом", "WARNING")
            leave()
            return
        QTimer.singleShot(
            DPI_RESTORE_POLL_MS,
            lambda: self._wait_dpi_running_then(True, leave, deadline=deadline),
        )

    def exit_stop_dpi(self, *, farewell: bool = True) -> None:
        exit_screen = self._begin_exit_screen(farewell, stop_dpi=True)
        self._prepare_full_exit(stop_dpi=True)
        log("Запрошен выход: остановить DPI и выйти", "INFO")

        def _leave() -> None:
            exit_screen.finish(self._quit_application)

        if self._start_async_stop_and_exit(on_stopped=_leave):
            return

        self._shutdown_dpi_before_exit_sync(reason="exit_stop_dpi")
        _leave()

    def _begin_exit_screen(self, farewell: bool, *, stop_dpi: bool):
        """Прощальный экран поверх окна; без него — сеанс, который выходит сразу."""
        if farewell:
            try:
                return self._window_port.begin_exit_screen(
                    stop_dpi=stop_dpi,
                    bypass_running=self._is_bypass_running(),
                )
            except Exception as e:
                log(f"Прощальный экран не показан: {e}", "DEBUG")
        return _ImmediateExit()

    def _is_bypass_running(self) -> bool:
        try:
            snapshot = self._runtime_feature.snapshot()
            return bool(getattr(snapshot, "running", getattr(snapshot, "launch_running", False)))
        except Exception:
            hidden_error()
            return False

    def exit_for_windows_session_end(self) -> None:
        close_state = self._close_state
        if bool(getattr(close_state, "windows_session_ending", False)):
            return

        close_state.windows_session_ending = True
        from utils.session_end import mark_ending

        mark_ending()  # остановка движка в эти секунды — не падение (orchestra_runner._engine_died)
        close_state.is_exiting = True
        close_state.closing_completely = True
        close_state.stop_dpi_on_exit = False

        log("Windows завершает сеанс: закрываем GUI без диалога", "INFO")
        self._window_port.persist_geometry(context="windows_session_end", level="DEBUG")
        self._window_port.persist_sidebar_state(context="windows_session_end", level="DEBUG")
        self._tray_feature.hide_icon_for_exit()
        self._try_fast_dpi_stop_for_windows_session_end()
        self._quit_application()

    def close_to_tray(self) -> bool:
        try:
            return bool(self._tray_feature.hide_to_tray(show_hint=True))
        except Exception as e:
            log(f"Ошибка сценария сворачивания в трей: {e}", "WARNING")

        return False

    def run_final_close_cleanup(self) -> None:
        from main.window_lifecycle_cleanup import detach_global_error_notifier

        detach_global_error_notifier()
        try:
            from ui.ui_freeze_watchdog import shutdown_ui_freeze_watchdog

            shutdown_ui_freeze_watchdog()
        except Exception:
            hidden_error()
        self._window_port.persist_geometry(context="закрытии", level="❌ ERROR")
        self._window_port.persist_sidebar_state(context="закрытии", level="❌ ERROR")

        self._cleanup_before_close()
        self._tray_feature.cleanup()

    def _prepare_full_exit(self, *, stop_dpi: bool) -> None:
        self._close_state.stop_dpi_on_exit = bool(stop_dpi)
        self._close_state.closing_completely = True

        self._window_port.persist_geometry(context="request_exit", level="DEBUG")
        self._window_port.persist_sidebar_state(context="request_exit", level="DEBUG")
        self._tray_feature.hide_icon_for_exit()

    def _start_async_stop_and_exit(self, *, on_stopped) -> bool:
        try:
            return bool(self._runtime_feature.stop_and_exit(on_stopped=on_stopped))
        except Exception as e:
            log(f"stop_and_exit_async не удалось: {e}", "WARNING")
            return False

    def _shutdown_dpi_before_exit_sync(self, *, reason: str) -> None:
        try:
            self._runtime_feature.shutdown_sync(reason=reason, include_cleanup=True)
        except Exception as e:
            log(f"Ошибка остановки DPI перед выходом: {e}", "WARNING")

    def _try_fast_dpi_stop_for_windows_session_end(self) -> None:
        try:
            self._runtime_feature.shutdown_sync(
                reason="windows_session_end",
                include_cleanup=False,
                cleanup_services=False,
                update_runtime_state=False,
            )
        except Exception as e:
            log(f"Быстрая остановка DPI при завершении Windows не удалась: {e}", "WARNING")

    def _quit_application(self) -> None:
        QApplication.closeAllWindows()
        QApplication.quit()

    def _cleanup_before_close(self) -> None:
        from main.window_lifecycle_cleanup import (
            cleanup_process_monitor_for_close,
            cleanup_runtime_threads_for_close,
            cleanup_subscription_for_close,
        )

        cleanup_process_monitor_for_close(self._runtime_feature)
        cleanup_subscription_for_close(self._premium_feature)
        self._window_port.cleanup_theme()
        self._window_port.cleanup_threaded_pages()
        self._window_port.cleanup_visual_and_proxy_resources(
            telegram_proxy_feature=self._telegram_proxy_feature,
        )
        cleanup_runtime_threads_for_close(self._runtime_feature)

__all__ = ["ApplicationLifecycle"]
