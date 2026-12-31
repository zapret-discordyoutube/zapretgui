from __future__ import annotations

from PyQt6.QtCore import QTimer

from log.log import log
from profile.launch_validation import PROGRAM_CLOSES, launch_trouble_level

from .discord_restart_flow import maybe_restart_discord_after_runtime_apply
from .status_feedback import set_runtime_owner_status


def _start_worker_result(runtime_owner) -> tuple[int | None, list[str]]:
    """Забирает уже готовый результат worker без обращения к runner/WinAPI."""
    worker = getattr(runtime_owner, "_dpi_start_worker", None)
    pid = getattr(worker, "started_pid", None)
    warnings = list(getattr(worker, "warnings", []) or [])
    return (pid if isinstance(pid, int) else None), warnings


def _finish_restart_request(runtime_owner, generation: int) -> None:
    completed_generation = int(generation or 0)
    if completed_generation <= 0:
        return
    runtime_owner._restart_completed_generation = max(
        int(runtime_owner._restart_completed_generation or 0),
        completed_generation,
    )
    runtime_owner._restart_active_start_generation = 0
    if completed_generation >= int(runtime_owner._restart_request_generation or 0):
        runtime_owner._restart_target_launch_method = ""


def show_launch_error_top(runtime_owner, message: str) -> None:
    """Показывает человеко-понятную ошибку запуска через верхний InfoBar."""
    bridge = runtime_owner._runtime_ui_bridge()
    if bridge is not None:
        bridge.show_launch_error(message)


def show_launch_warning_top(runtime_owner, message: str) -> None:
    bridge = runtime_owner._runtime_ui_bridge()
    if bridge is not None:
        bridge.show_launch_warning(message)


def _runtime_events(runtime_owner):
    return getattr(getattr(runtime_owner, "_runtime_feature", None), "events", None)


def forget_game_protection(runtime_owner) -> None:
    """Обход запустился или его остановили: ждать закрытия игры больше незачем."""
    forget = getattr(_runtime_events(runtime_owner), "forget_game_protection", None)
    if callable(forget):
        forget()


def wait_for_game_protection(runtime_owner, action: str, message: str = "") -> bool:
    """Отложить до закрытия игры, защита которой не даёт открыть фильтры; ``message`` — ошибка запуска, если она была."""
    from winws_runtime.health.game_protection import is_filter_refusal

    if message and not is_filter_refusal(message):
        return False
    wait = getattr(_runtime_events(runtime_owner), "wait_for_game_protection", None)
    return bool(callable(wait) and wait(action))


def on_dpi_start_finished(runtime_owner, success, error_message):
    """Обрабатывает завершение асинхронного запуска DPI."""
    completed_restart_generation = int(runtime_owner._restart_active_start_generation or 0)
    try:
        runtime_owner._runtime_service().set_busy(False)

        if success:
            pid, warnings = _start_worker_result(runtime_owner)
            runtime_owner._pending_launch_warnings = warnings
            runtime_owner._mark_runtime_running(pid=pid)
            forget_game_protection(runtime_owner)
            _finish_restart_request(runtime_owner, completed_restart_generation)

            log("DPI запущен асинхронно", "INFO")
            set_runtime_owner_status(runtime_owner, "✅ DPI успешно запущен")
            maybe_restart_discord_after_runtime_apply(runtime_owner, skip_first_start=True)

            pending_warnings = list(runtime_owner._pending_launch_warnings or [])
            runtime_owner._pending_launch_warnings = []
            for warning_text in pending_warnings:
                log(f"Launch warning: {warning_text}", "WARNING")
                QTimer.singleShot(150, lambda text=warning_text: show_launch_warning_top(runtime_owner, text))
        else:
            _finish_restart_request(runtime_owner, completed_restart_generation)
            if PROGRAM_CLOSES in str(error_message or ""):
                # человек сам закрыл программу во время запуска: ни уведомления, ни строки об ошибке
                log(PROGRAM_CLOSES, "INFO")
                runtime_owner._mark_runtime_stopped()
                return
            level = launch_trouble_level(error_message)
            log(f"Ошибка асинхронного запуска DPI: {error_message}", level)
            set_runtime_owner_status(runtime_owner, f"❌ Ошибка запуска: {error_message}" if level != "INFO" else str(error_message))
            show_launch_error_top(runtime_owner, error_message)
            runtime_owner._mark_runtime_failed(error_message)
            wait_for_game_protection(runtime_owner, "start", str(error_message or "-"))

    except Exception as e:
        log(f"Ошибка при обработке результата запуска DPI: {e}", "❌ ERROR")
        runtime_owner._runtime_service().set_busy(False)
        set_runtime_owner_status(runtime_owner, f"Ошибка: {e}")
    finally:
        if runtime_owner._restart_request_generation > runtime_owner._restart_completed_generation:
            QTimer.singleShot(0, runtime_owner._process_pending_restart_request)
        if runtime_owner._presets_switch_requested_generation > runtime_owner._presets_switch_completed_generation:
            QTimer.singleShot(0, runtime_owner._process_pending_presets_switch)


def on_dpi_stop_finished(runtime_owner, success, error_message):
    """Обрабатывает завершение асинхронной остановки DPI."""
    restart_generation_after_stop = int(runtime_owner._restart_pending_stop_generation or 0)
    try:
        runtime_owner._runtime_service().set_busy(False)

        if success:
            log("DPI остановлен асинхронно", "INFO")
            if error_message:
                set_runtime_owner_status(runtime_owner, f"✅ {error_message}")
            else:
                set_runtime_owner_status(runtime_owner, "✅ DPI успешно остановлен")
            runtime_owner._mark_runtime_stopped()
            forget_game_protection(runtime_owner)
            if restart_generation_after_stop >= int(runtime_owner._restart_force_stop_generation or 0):
                runtime_owner._restart_force_stop_generation = 0

            if restart_generation_after_stop > runtime_owner._restart_completed_generation:
                runtime_owner._restart_pending_stop_generation = 0
                runtime_owner._restart_active_start_generation = max(
                    restart_generation_after_stop,
                    runtime_owner._restart_request_generation,
                )
                target_launch_method = str(
                    getattr(runtime_owner, "_restart_target_launch_method", "") or ""
                ).strip().lower()
                runtime_owner.start_dpi_async(
                    launch_method=target_launch_method or None,
                )
                return
        else:
            log(f"Ошибка асинхронной остановки DPI: {error_message}", "❌ ERROR")
            set_runtime_owner_status(runtime_owner, f"❌ Ошибка остановки: {error_message}")

            # Stop worker возвращает False только если после его собственных
            # фоновых проверок процесс всё ещё жив.
            runtime_owner._mark_runtime_running()
            if restart_generation_after_stop >= int(runtime_owner._restart_force_stop_generation or 0):
                runtime_owner._restart_force_stop_generation = 0

            runtime_owner._restart_pending_stop_generation = 0
            _finish_restart_request(runtime_owner, restart_generation_after_stop)

    except Exception as e:
        log(f"Ошибка при обработке результата остановки DPI: {e}", "❌ ERROR")
        set_runtime_owner_status(runtime_owner, f"Ошибка: {e}")
    finally:
        if runtime_owner._presets_switch_requested_generation > runtime_owner._presets_switch_completed_generation:
            QTimer.singleShot(0, runtime_owner._process_pending_presets_switch)


def on_stop_and_exit_finished(runtime_owner):
    """DPI остановлен: передаёт управление владельцу выхода из программы."""
    set_runtime_owner_status(runtime_owner, "Завершение...")
    after_stop = runtime_owner._after_stop_and_exit
    runtime_owner._after_stop_and_exit = None
    if after_stop is not None:
        after_stop()


def cleanup_threads(runtime_owner):
    """Очищает все потоки при закрытии приложения."""
    try:
        for thread_attr, log_message in (
            ("_dpi_start_thread", "Останавливаем поток запуска DPI..."),
            ("_dpi_stop_thread", "Останавливаем поток остановки DPI..."),
            ("_stop_exit_thread", "Останавливаем поток stop-and-exit..."),
            ("_discord_restart_thread", "Останавливаем поток перезапуска Discord..."),
        ):
            thread = getattr(runtime_owner, thread_attr, None)
            if thread is None:
                continue
            if thread.isRunning():
                log(log_message, "DEBUG")
                thread.quit()
            else:
                setattr(runtime_owner, thread_attr, None)

    except Exception as e:
        log(f"Ошибка при очистке потоков DPI runtime: {e}", "❌ ERROR")
