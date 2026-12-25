from __future__ import annotations

"""Сервис установки обновления для страницы «Серверы».

Живёт в главном потоке, весь путь установки (``flow.run_update_install``)
отдаёт одному фоновому потоку с одним признаком отмены. Страница только
показывает этапы и прогресс.

После успешной передачи установщику программа закрывается штатно: выход
запрашивается в главном потоке и без остановки DPI — его уже остановил путь
установки.

Поток фоновый (daemon), как у проверки: скачивание длится минуты и не должно
ни занимать общую очередь фоновых задач, ни задерживать закрытие программы.
"""

import threading
from collections.abc import Callable

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from log.log import log

from ..dpi_guard import DpiGuard
from .contracts import UpdateNotNeeded
from .downloader import CancellationToken, UpdateCancelled, UpdatePipelineError
from .flow import run_update_install


EXIT_HEAD_START_MS = 300
# Причины «сервер не ответил»: 17 из 28 человек с такой ошибкой обновились со следующей попытки (22.0.1.103–107). Ошибкой
# журнала становится только то, что повторилось столько раз подряд.
NETWORK_CODES = frozenset({"net", "meta", "nosig"})
NETWORK_FAILURES_TO_REPORT = 3


class UpdateInstallService(QObject):
    stage_changed = pyqtSignal(str)
    progress = pyqtSignal(int, int, int)
    downloaded = pyqtSignal()
    launched = pyqtSignal()
    failed = pyqtSignal(str)
    busy_changed = pyqtSignal(bool)

    _task_stage = pyqtSignal(int, str)
    _task_progress = pyqtSignal(int, int, int, int)
    _task_dpi_stopped = pyqtSignal(int)
    _task_downloaded = pyqtSignal(int)
    _task_done = pyqtSignal(int, str)
    # Запуск DPI обратно выполняется в главном потоке: он создаёт потоки
    # и таймеры Qt, которые в обычном фоновом потоке не сработали бы.
    _task_restart_dpi = pyqtSignal()

    def __init__(
        self,
        *,
        runtime_actions,
        run_install: Callable[..., None] = run_update_install,
        note_failure: Callable[[str, str], None] | None = None,
        parent=None,
    ) -> None:
        """``note_failure(версия, код)`` — запомнить, почему версия не скачалась
        или не дошла до установщика: сервер очереди узнает причину."""
        super().__init__(parent)
        self._runtime_actions = runtime_actions
        self._run_install = run_install
        self._note_failure = note_failure
        self._generation = 0
        self._token: CancellationToken | None = None
        self._busy = False
        self._shutting_down = False
        self._network_failures = 0
        self._task_stage.connect(self._on_task_stage)
        self._task_progress.connect(self._on_task_progress)
        self._task_dpi_stopped.connect(self._on_task_dpi_stopped)
        self._task_downloaded.connect(self._on_task_downloaded)
        self._task_done.connect(self._on_task_done)
        self._task_restart_dpi.connect(self._on_task_restart_dpi)

    @property
    def is_busy(self) -> bool:
        return self._busy

    def start(self, requested_version: str, *, splash=None, start_in_tray: bool = False) -> bool:
        """Начинает установку. False — если она уже идёт.

        ``splash`` — ``RestartSplashSpec`` окна-продолжения: оно держит
        обновление на экране, пока старая версия закрыта, а новая не открылась.
        ``start_in_tray`` — новая версия откроется в трее, без окна.
        """
        if self._busy or self._shutting_down:
            return False
        self._generation += 1
        generation = self._generation
        token = CancellationToken()
        self._token = token
        self._set_busy(True)
        log(f"Запуск установки обновления v{requested_version}", "🔄 UPDATE")

        def emit(signal, *args) -> None:
            try:
                signal.emit(*args)
            except RuntimeError:
                pass

        dpi = DpiGuard(
            is_any_running=self._runtime_actions.is_any_running,
            shutdown_sync=self._runtime_actions.shutdown_sync,
            is_available=self._runtime_actions.is_available,
            restart=lambda: emit(self._task_restart_dpi),
            on_stopped=lambda: emit(self._task_dpi_stopped, generation),
            allow_restore=lambda: not self._shutting_down,
        )

        def run() -> None:
            error = ""
            try:
                self._run_install(
                    str(requested_version or ""),
                    token=token,
                    dpi=dpi,
                    on_stage=lambda text: emit(self._task_stage, generation, str(text)),
                    on_progress=lambda percent, done, total: emit(
                        self._task_progress, generation, int(percent), int(done), int(total)
                    ),
                    on_downloaded=lambda: emit(self._task_downloaded, generation),
                    splash=splash,
                    start_in_tray=bool(start_in_tray),
                )
            except UpdateCancelled:
                error = "Обновление остановлено"
            except UpdateNotNeeded as exc:
                # эта версия уже стоит или вышла новее: не сбой (автоотчёты 2026-12-21 — 27 «ошибок» за полчаса)
                error = str(exc)
                log(f"Обновление пропущено: {error}", "INFO")
            except Exception as exc:
                error = str(exc) or type(exc).__name__
                # подробности — в скобках: база отчётов складывает строки по началу, и одна беда «серверы не ответили»
                # расходилась на восемь видов по порядку перечисления серверов
                reason, _dot, details = error.partition(". ")
                log(f"Обновление не установлено: {reason}{f' ({details})' if details else ''}", self._failure_level(exc))
                self._remember_failure(str(requested_version or ""), exc)
            emit(self._task_done, generation, error)

        threading.Thread(target=run, name="update-install", daemon=True).start()
        return True

    def _failure_level(self, exc: Exception) -> str:
        if getattr(exc, "code", "") not in NETWORK_CODES:
            self._network_failures = 0
            return "🔁❌ ERROR"
        self._network_failures += 1
        return "🔁❌ ERROR" if self._network_failures >= NETWORK_FAILURES_TO_REPORT else "🔁 UPDATE"

    def _remember_failure(self, version: str, exc: Exception) -> None:
        # Неизвестная ошибка — тоже причина: «other» лучше молчания.
        code = getattr(exc, "code", "other") if isinstance(exc, UpdatePipelineError) else "other"
        if not code or self._note_failure is None:
            return
        try:
            self._note_failure(version, str(code))
        except Exception as note_error:
            log(f"Причина неудачи обновления не записана: {note_error}", "WARNING")

    def cancel(self) -> None:
        if self._token is not None:
            self._token.cancel()

    def shutdown(self) -> None:
        """Закрытие программы: работа останавливается, DPI обратно не запускается."""
        self._shutting_down = True
        self.cancel()
        self._generation += 1
        self._set_busy(False)

    def _on_task_stage(self, generation: int, text: str) -> None:
        if generation == self._generation and text:
            self.stage_changed.emit(text)

    def _on_task_progress(self, generation: int, percent: int, done: int, total: int) -> None:
        if generation == self._generation:
            self.progress.emit(percent, done, total)

    def _on_task_downloaded(self, generation: int) -> None:
        if generation == self._generation:
            self.downloaded.emit()

    def _on_task_dpi_stopped(self, _generation: int) -> None:
        # Остановка уже случилась: состояние отмечаем даже для устаревшей задачи.
        self._runtime_actions.mark_stopped()

    def _on_task_done(self, generation: int, error: str) -> None:
        if generation != self._generation:
            return
        self._token = None
        self._set_busy(False)
        if error:
            self.failed.emit(error)
            return
        log("Установка новой версии запущена; приложение закрывается штатно", "🔁 UPDATE")
        self.launched.emit()
        # Без прощального экрана: человек видит окно обновления, а не «до встречи».
        # Небольшая пауза — чтобы ответ команде (zapret-cli update install) ушёл раньше, чем закроется программа.
        QTimer.singleShot(EXIT_HEAD_START_MS, lambda: self._runtime_actions.request_exit(stop_dpi=False, farewell=False))

    def _on_task_restart_dpi(self) -> None:
        if self._shutting_down:
            return
        try:
            self._runtime_actions.restart()
        except Exception as exc:
            log(f"Не удалось запустить DPI обратно: {exc}", "❌ ERROR")

    def _set_busy(self, busy: bool) -> None:
        if self._busy != busy:
            self._busy = busy
            self.busy_changed.emit(busy)


__all__ = ["UpdateInstallService"]
