from __future__ import annotations

import time

from PyQt6.QtCore import QObject, pyqtSignal

from log.log import log
from settings.mode import is_orchestra_launch_method, is_preset_launch_method
from winws_runtime.engine.process_control import LATE_EXIT_WAIT_SECONDS
from winws_runtime.runners.engine_spawn import forbid_starts, starts_forbidden
from winws_runtime.runtime.sync_shutdown import shutdown_runtime_sync
from app.performance_metrics import log_ui_timing_since
from utils.hidden_errors import hidden_error


class PresetLaunchStopWorker(QObject):
    """Worker для асинхронной остановки прямого launch-runtime."""

    finished = pyqtSignal(bool, str)
    progress = pyqtSignal(str)

    def __init__(
        self,
        launch_method,
        *,
        runtime_feature,
        runtime_api,
        force_cleanup: bool = False,
        cleanup_services: bool = True,
    ):
        super().__init__()
        self.launch_method = launch_method
        self._runtime_feature = runtime_feature
        self._runtime_api = runtime_api
        self.force_cleanup = bool(force_cleanup)
        self.cleanup_services = bool(cleanup_services)

    def _get_winws_exe(self) -> str:
        from settings.mode import exe_path_for_launch_method

        return exe_path_for_launch_method(self.launch_method)

    def run(self):
        _metric_started_at = time.perf_counter()
        try:
            try:
                self.progress.emit("Остановка DPI...")

                runtime_api = self._runtime_api
                process_running = runtime_api.has_residual_processes(silent=True)
                if (not process_running) and not self.force_cleanup:
                    if self.cleanup_services:
                        # Процесс уже не работает (например, упал), но драйвер
                        # WinDivert мог остаться загруженным. Окончательная
                        # остановка убирает и его.
                        runtime_api.cleanup_windivert_service()
                    self.progress.emit("DPI уже остановлен")
                    self.finished.emit(True, "DPI уже был остановлен")
                    return
                if not process_running and self.force_cleanup:
                    self.progress.emit("Очищаем состояние предыдущего режима...")

                self.progress.emit("Завершение процессов...")

                if is_orchestra_launch_method(self.launch_method):
                    success = self._stop_orchestra()
                elif is_preset_launch_method(self.launch_method):
                    success = self._stop_preset_mode()
                else:
                    success = self._stop_preset_mode()

                if success:
                    self.progress.emit("DPI успешно остановлен")
                    self.finished.emit(True, "")
                else:
                    self.finished.emit(False, "Не удалось полностью остановить процесс")

            except Exception as e:
                error_msg = f"Ошибка остановки DPI: {str(e)}"
                log(error_msg, "❌ ERROR")
                self.finished.emit(False, error_msg)
        finally:
            # Замер горячего действия (переключение/сохранение/стратегия/старт):
            # по журналу видно, сколько оно реально длится у пользователя.
            log_ui_timing_since("worker", "dpi", "dpi_stop.run", _metric_started_at, important=True)

    def _stop_preset_mode(self):
        try:
            return self._shutdown_runtime(reason=f"preset_stop_worker:{self.launch_method}")

        except Exception as e:
            log(f"Ошибка прямой остановки: {e}", "❌ ERROR")
            return False

    def _stop_orchestra(self):
        try:
            return self._shutdown_runtime(reason="orchestra_stop_worker")

        except Exception as e:
            log(f"Ошибка остановки оркестратора: {e}", "❌ ERROR")
            return False

    def _shutdown_runtime(self, *, reason: str) -> bool:
        result = shutdown_runtime_sync(
            runtime_feature=self._runtime_feature,
            reason=reason,
            include_cleanup=self.cleanup_services,
            cleanup_services=self.cleanup_services,
            update_runtime_state=False,
            late_exit_wait=LATE_EXIT_WAIT_SECONDS,
        )
        return not result.still_running


class PresetSwitchWorker(QObject):
    """Worker для быстрого переключения running preset без общего restart pipeline."""

    EXIT_MAY_CUT = staticmethod(starts_forbidden)

    finished = pyqtSignal(bool, str, int, str, bool)
    progress = pyqtSignal(str)

    def __init__(self, presets_feature, launch_method: str, generation: int, is_generation_current):
        super().__init__()
        self._presets_feature = presets_feature
        from settings.mode import normalize_launch_method

        self.launch_method = normalize_launch_method(launch_method, default="")
        self.generation = int(generation)
        self._is_generation_current = is_generation_current
        self.started_pid: int | None = None

    def _get_winws_exe(self) -> str:
        from settings.mode import exe_path_for_launch_method

        return exe_path_for_launch_method(self.launch_method)

    def run(self):
        _metric_started_at = time.perf_counter()
        try:
            try:
                if not is_preset_launch_method(self.launch_method):
                    self.finished.emit(
                        False,
                        f"Неподдерживаемый метод preset switch: {self.launch_method}",
                        self.generation,
                        self.launch_method,
                        False,
                    )
                    return

                if not bool(self._is_generation_current(self.generation)):
                    self.finished.emit(True, "", self.generation, self.launch_method, True)
                    return

                self.progress.emit("Применяем пресет...")

                from platforms import current as current_platform

                snapshot = self._presets_feature.get_launch_snapshot(
                    self.launch_method,
                    require_filters=True,
                )
                preset = snapshot.to_launch_preset()

                if not bool(self._is_generation_current(self.generation)):
                    self.finished.emit(True, "", self.generation, self.launch_method, True)
                    return

                runner = current_platform().engine.runner(self._get_winws_exe())
                success = bool(
                    runner.switch_preset_file_fast(
                        str(preset.preset_path),
                        preset.display_name,
                        is_current=lambda: bool(self._is_generation_current(self.generation)),
                    )
                )

                if success:
                    # PID нужен и stale-финишу: устаревшее поколение могло уже
                    # переключить процесс, и snapshot обязан узнать нового владельца.
                    try:
                        runner_snapshot = runner.get_runner_state_snapshot()
                        pid = getattr(runner_snapshot, "pid", None)
                        self.started_pid = pid if isinstance(pid, int) else None
                    except Exception:
                        hidden_error()
                        self.started_pid = None

                if not bool(self._is_generation_current(self.generation)):
                    self.finished.emit(success, "", self.generation, self.launch_method, True)
                    return

                if not success:
                    short_error = str(getattr(runner, "last_error", "") or "").strip()
                    if not short_error:
                        short_error = "Не удалось применить выбранный пресет"
                    self.finished.emit(False, short_error, self.generation, self.launch_method, False)
                    return

                self.finished.emit(True, "", self.generation, self.launch_method, False)
            except Exception as e:
                self.finished.emit(False, str(e), self.generation, self.launch_method, False)
        finally:
            # Замер горячего действия (переключение/сохранение/стратегия/старт):
            # по журналу видно, сколько оно реально длится у пользователя.
            log_ui_timing_since("worker", "dpi", "preset_switch.run", _metric_started_at, important=True)


class StopAndExitWorker(QObject):
    """Worker для остановки DPI и выхода из программы."""

    finished = pyqtSignal()
    progress = pyqtSignal(str)

    def __init__(self, *, runtime_feature):
        super().__init__()
        self._runtime_feature = runtime_feature
        snapshot = runtime_feature.objects.runtime_service.snapshot()
        self.launch_method = str(getattr(snapshot, "launch_method", "") or "").strip().lower()

    def _get_winws_exe(self) -> str:
        from settings.mode import exe_path_for_launch_method

        return exe_path_for_launch_method(self.launch_method)

    def run(self):
        try:
            self.progress.emit("Остановка DPI перед закрытием...")
            forbid_starts()  # запуск, который ещё готовится, иначе поднял бы движок уже после этой остановки
            shutdown_runtime_sync(
                runtime_feature=self._runtime_feature,
                reason=f"stop_and_exit_worker:{self.launch_method}",
                include_cleanup=True,
                update_runtime_state=True,
            )

            self.progress.emit("Завершение работы...")
            self.finished.emit()

        except Exception as e:
            log(f"Ошибка при остановке перед закрытием: {e}", "❌ ERROR")
            self.finished.emit()
