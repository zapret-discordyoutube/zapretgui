"""What an update may do with Zapret: stop it for the replacement of the files, start it again, close the program."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class UpdateRuntimeActions:
    is_any_running: Callable[..., bool]
    shutdown_sync: Callable[..., object]
    is_available: Callable[..., bool]
    restart: Callable[..., object]
    mark_stopped: Callable[..., object]
    request_exit: Callable[..., object]


def build_update_runtime_actions(runtime_feature, *, request_exit: Callable[..., object]) -> UpdateRuntimeActions:
    def _mark_stopped() -> None:
        runtime_service = runtime_feature.objects.runtime_service
        if runtime_service is not None:
            runtime_service.mark_stopped(clear_error=True)

    return UpdateRuntimeActions(
        is_any_running=runtime_feature.is_any_running,
        # Остановки обновлятора идут из фоновых потоков, поэтому runtime-state
        # (и UI-подписчиков) обновляет GUI-поток, а не фоновый поток.
        shutdown_sync=runtime_feature.shutdown_sync_from_worker,
        is_available=runtime_feature.is_available,
        restart=runtime_feature.restart,
        mark_stopped=_mark_stopped,
        request_exit=request_exit,
    )


__all__ = ["UpdateRuntimeActions", "build_update_runtime_actions"]
