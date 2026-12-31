from __future__ import annotations

from dataclasses import dataclass

from log.log import log
from utils.hidden_errors import hidden_error


@dataclass(frozen=True, slots=True)
class RuntimeShutdownResult:
    had_running_processes: bool
    stop_ok: bool
    cleanup_ok: bool
    still_running: bool
    leaving: tuple[int, ...] = ()  # завершены, но Windows их так и не закрыла: файлы движка ещё заняты


def _resolve_launch_method(runtime_feature) -> str:
    try:
        runtime_service = runtime_feature.objects.runtime_service
        snapshot = runtime_service.snapshot()
        method = str(getattr(snapshot, "launch_method", "") or "").strip().lower()
        if method:
            return method
    except Exception:
        hidden_error()

    from settings.mode import DEFAULT_LAUNCH_METHOD

    return DEFAULT_LAUNCH_METHOD


def _resolve_runtime_api(runtime_feature, launch_method: str):
    _ = launch_method
    runtime_api = runtime_feature.objects.launch_runtime_api
    if runtime_api is not None:
        return runtime_api

    raise RuntimeError("Runtime API is not initialized")


def resolve_launch_method(runtime_feature) -> str:
    """Текущий launch method: нужен вызывающим, которые обновляют state отдельно."""
    return _resolve_launch_method(runtime_feature)


def apply_runtime_state_after_shutdown(
    *,
    runtime_service,
    still_running: bool,
    launch_method: str,
) -> None:
    """Приводит runtime-state к результату остановки.

    Вынесено отдельно, потому что вызывающие из фоновых потоков (BlockCheck)
    обязаны применять это в GUI-потоке, а не там, где выполнялась остановка.
    """
    try:
        if runtime_service is None:
            return
        if still_running:
            runtime_service.bootstrap_probe(True, launch_method=launch_method)
        else:
            runtime_service.mark_stopped(clear_error=True)
    except Exception as e:
        log(f"Ошибка обновления runtime state в sync shutdown: {e}", "DEBUG")


def shutdown_runtime_sync(
    *,
    runtime_feature,
    reason: str = "",
    include_cleanup: bool = True,
    cleanup_services: bool = True,
    update_runtime_state: bool = True,
    keep_runner: bool = False,
    late_exit_wait: float = 0.0,
) -> RuntimeShutdownResult:
    """Синхронно останавливает DPI.

    `keep_runner=True` — для остановки прямо перед новым запуском: runner
    остаётся тем же, и следующий запуск берёт уже собранный им @config.

    `late_exit_wait` — сколько секунд ждать движок, который уже завершён, но
    которого Windows ещё закрывает. Только для фоновых потоков.
    """
    launch_method = _resolve_launch_method(runtime_feature)
    runtime_api = _resolve_runtime_api(runtime_feature, launch_method)
    runtime_service = runtime_feature.objects.runtime_service

    had_running_processes = bool(runtime_api.has_residual_processes(silent=True))
    stop_ok = True
    cleanup_ok = True

    if reason:
        log(f"Sync runtime shutdown requested: {reason}", "INFO")

    # Оркестратор — первым: runner пресета (остаётся от прошлого режима) закрывает все движки подряд, и оркестратор
    # узнавал о «Стоп» последним: писал «Движок обхода закрылся сам» и слал об этом отчёт (29.12.2026, ZAP-02BE)
    try:
        orchestra_feature = runtime_feature.dependencies.orchestra_feature
        if orchestra_feature is not None:
            try:
                stop_ok = bool(orchestra_feature.stop_runner()) and stop_ok
            except Exception as e:
                stop_ok = False
                log(f"Ошибка остановки оркестратора при синхронном завершении: {e}", "DEBUG")
    except Exception:
        hidden_error()

    try:
        from platforms import current as current_platform

        engine = current_platform().engine
        runner = engine.current_runner()
        if runner is not None:
            try:
                stop_ok = bool(runner.stop(cleanup_services=cleanup_services)) and stop_ok
            except Exception as e:
                stop_ok = False
                log(f"Ошибка остановки текущего runner в sync shutdown: {e}", "DEBUG")
            finally:
                if not keep_runner:
                    try:
                        engine.invalidate_runner()
                    except Exception:
                        hidden_error()
    except Exception as e:
        stop_ok = False
        log(f"Ошибка доступа к runner в sync shutdown: {e}", "DEBUG")

    try:
        # Runner обычно уже добил все winws; второй круг с паузами нужен,
        # только если что-то осталось (или runner-а не было вовсе).
        if runtime_api.has_residual_processes(silent=True):
            stop_ok = bool(runtime_api.stop_all_processes()) and stop_ok
        # Прежний движок после обновления (.update): перед запуском он держит обход до нового, а при полной
        # остановке его больше никто не остановит (22.0.1.93: «Стоп» четыре раза подряд отвечал ошибкой).
        if not keep_runner and runtime_api.has_residual_processes(silent=True):
            stop_ok = bool(runtime_api.stop_moved_engines()) and stop_ok
    except Exception as e:
        stop_ok = False
        log(f"Ошибка stop_all_processes в sync shutdown: {e}", "DEBUG")

    leaving: tuple[int, ...] = ()
    try:
        leaving = tuple(runtime_api.wait_leaving_engines(late_exit_wait))
    except Exception as e:
        log(f"Ошибка ожидания закрытия движка в sync shutdown: {e}", "DEBUG")

    if include_cleanup:
        try:
            cleanup_ok = bool(runtime_api.cleanup_windivert_service())
        except Exception as e:
            cleanup_ok = False
            log(f"Ошибка cleanup_windivert_service в sync shutdown: {e}", "DEBUG")

    still_running = bool(runtime_api.has_residual_processes(silent=True))

    if update_runtime_state:
        apply_runtime_state_after_shutdown(
            runtime_service=runtime_service,
            still_running=still_running,
            launch_method=launch_method,
        )

    return RuntimeShutdownResult(
        had_running_processes=had_running_processes,
        stop_ok=stop_ok,
        cleanup_ok=cleanup_ok,
        still_running=still_running,
        leaving=leaving,
    )
