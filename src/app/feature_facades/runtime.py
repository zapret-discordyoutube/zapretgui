from __future__ import annotations

from dataclasses import InitVar
from dataclasses import dataclass
from dataclasses import field
from collections.abc import Callable
from typing import Any

from app.feature_facades.runtime_parts import RuntimeCommandPort
from app.feature_facades.runtime_parts import RuntimeDependencies
from app.feature_facades.runtime_parts import RuntimeEvents
from app.feature_facades.runtime_parts import RuntimeLifecyclePort
from app.feature_facades.runtime_parts import RuntimeObjects
from app.feature_facades.runtime_parts import RuntimeUiPort


@dataclass(slots=True)
class RuntimeFeature:
    qt_parent: InitVar[Any] = None
    runtime_service: InitVar[Any] = None
    presets_feature: InitVar[Any] = None
    profile_feature: InitVar[Any] = None
    ui_state: InitVar[Any] = None
    orchestra_feature: InitVar[Any] = None
    startup_state: InitVar[Any] = None
    mark_stop_and_exit_requested: InitVar[Any] = None
    ui_port: RuntimeUiPort = field(init=False)
    lifecycle: RuntimeLifecyclePort = field(init=False)
    dependencies: RuntimeDependencies = field(init=False)
    objects: RuntimeObjects = field(init=False)
    events: RuntimeEvents = field(init=False)
    commands: RuntimeCommandPort = field(init=False)
    launch_control: Any = field(init=False, default=None)  # winws_runtime.launch_control.LaunchControl

    def __post_init__(
        self,
        qt_parent: Any,
        runtime_service: Any,
        presets_feature: Any,
        profile_feature: Any,
        ui_state: Any,
        orchestra_feature: Any,
        startup_state: Any,
        mark_stop_and_exit_requested: Any,
    ) -> None:
        self.ui_port = RuntimeUiPort()
        self.lifecycle = RuntimeLifecyclePort(
            startup_state=startup_state,
            qt_parent=qt_parent,
            mark_stop_and_exit_requested_callback=mark_stop_and_exit_requested,
        )
        self.dependencies = RuntimeDependencies(
            presets_feature=presets_feature,
            profile_feature=profile_feature,
            orchestra_feature=orchestra_feature,
        )
        self.objects = RuntimeObjects(runtime_service=runtime_service)
        self.events = RuntimeEvents(
            runtime_service=runtime_service,
            ui_port=self.ui_port,
            ui_state=ui_state,
            qt_parent=self.lifecycle.qt_parent,
        )
        self.commands = RuntimeCommandPort(self)
        # Авто-рестарт после неожиданной смерти процесса идёт через command port.
        self.events.command_port = self.commands
        if ui_state is not None and hasattr(ui_state, "subscribe"):
            # монитор сообщает о чужих winws только при смене их набора: запуск, упавший из-за копии, которая уже
            # работала, иначе так и не показал бы кнопку (win10 2026-12-21) — набор оценивается заново при смене фазы
            ui_state.subscribe(
                lambda _state, _changed: self.objects.recheck_foreign_processes(),
                fields={"launch_phase", "launch_running"},
            )

    def is_available(self) -> bool:
        return self.objects.is_available()

    def is_running(self) -> bool:
        return self.objects.is_running()

    def is_any_running(self, *, silent: bool = True) -> bool:
        return self.objects.is_any_running(silent=silent)

    def current_process_pid(self, launch_method: str) -> int | None:
        return self.objects.current_process_pid(launch_method)

    def configure_runtime_ui_bridge(self, bridge) -> None:
        self.ui_port.configure_runtime_ui_bridge(bridge)

    def snapshot(self):
        return self.objects.snapshot()

    def init_launch_runtime_api(self) -> None:
        self.commands.init_launch_runtime_api()

    def configure_launch_control(self, control) -> None:
        self.launch_control = control

    def configure_notifications(self, *, notify) -> None:
        self.ui_port.configure_notifications(notify=notify)
        from winws_runtime.runtime.foreign_winws import ForcedClose

        self.objects.notify = notify  # предупреждение о чужом winws с кнопкой (observe_foreign_processes)
        self.objects.close_foreign = ForcedClose(lambda: self.objects.notify)
        self.objects.start_again = lambda: self.start(skip_conflict_prompt=True)

    def configure_installation_repair(self, *, updater_feature) -> None:
        from app.feature_facades.installation_repair import build_installation_repair_port

        self.events.repair_port = build_installation_repair_port(
            updater_feature=updater_feature,
            ui_port=self.ui_port,
        )

    def init_launch_runtime(self) -> None:
        self.commands.init_launch_runtime()

    def init_process_monitor(self) -> None:
        self.commands.init_process_monitor()

    def cleanup_process_monitor(self) -> None:
        self.objects.cleanup_process_monitor()

    def init_core_startup(self) -> None:
        self.commands.init_core_startup()

    def start(
        self,
        selected_mode: Any = None,
        launch_method: Any = None,
        *,
        skip_conflict_prompt: bool = False,
        startup_autostart: bool = False,
    ) -> bool:
        return self.commands.start(
            selected_mode=selected_mode,
            launch_method=launch_method,
            skip_conflict_prompt=skip_conflict_prompt,
            startup_autostart=startup_autostart,
        )

    def transition_pipeline_in_progress(self, launch_method: str | None = None) -> bool:
        return self.objects.transition_pipeline_in_progress(launch_method)

    def stop(
        self,
        *,
        force_cleanup: bool = False,
        cleanup_services: bool = True,
    ) -> bool:
        """Останавливает обход по просьбе пользователя.

        Это окончательная остановка, а не шаг перезапуска, поэтому после неё
        драйвер WinDivert выгружается (если им никто не пользуется) и его
        служба исчезает из системы. Перезапуск и смена режима идут другим
        путём и драйвер не трогают.
        """
        return self.commands.stop(
            force_cleanup=force_cleanup,
            cleanup_services=cleanup_services,
        )

    def restart(self, *, force_full_stop: bool = False) -> bool:
        return self.commands.restart(force_full_stop=force_full_stop)

    def switch_preset(self, method: str | None = None) -> bool:
        return self.commands.switch_preset(method)

    def stop_and_exit(self, *, on_stopped: Callable[[], None]) -> bool:
        return self.commands.stop_and_exit(on_stopped=on_stopped)

    def cleanup_threads(self) -> bool:
        return self.commands.cleanup_threads()

    def shutdown_sync(
        self,
        *,
        reason: str = "",
        include_cleanup: bool = True,
        cleanup_services: bool = True,
        update_runtime_state: bool = True,
        late_exit_wait: float = 0.0,
    ):
        return self.commands.shutdown_sync(
            reason=reason,
            include_cleanup=include_cleanup,
            cleanup_services=cleanup_services,
            update_runtime_state=update_runtime_state,
            late_exit_wait=late_exit_wait,
        )

    def shutdown_sync_from_worker(
        self,
        *,
        reason: str = "",
        include_cleanup: bool = True,
        cleanup_services: bool = True,
        update_runtime_state: bool = True,
        late_exit_wait: float = 0.0,
    ):
        """Остановка из фонового потока: runtime-state применяется в GUI-потоке."""
        return self.commands.shutdown_sync_from_worker(
            reason=reason,
            include_cleanup=include_cleanup,
            cleanup_services=cleanup_services,
            update_runtime_state=update_runtime_state,
            late_exit_wait=late_exit_wait,
        )

    def start_autostart(self, launch_method: str | None = None) -> bool:
        return self.commands.start_autostart(launch_method)

    def handle_launch_method_changed(self, method: str, *, autostart_enabled: bool, set_status=None):
        return self.commands.handle_launch_method_changed(
            method,
            autostart_enabled=autostart_enabled,
            set_status=set_status,
        )

    def create_preset_runtime_coordinator(self, **kwargs):
        return self.commands.create_preset_runtime_coordinator(**kwargs)

    def resume_start_after_conflict_resolution(
        self,
        request_id: int,
        *,
        close_conflicts: bool,
    ) -> bool:
        return self.commands.resume_start_after_conflict_resolution(
            request_id,
            close_conflicts=close_conflicts,
        )

    def prepare_launch_conflict_resolution(self, request_id: int, *, close_conflicts: bool) -> tuple[bool, str]:
        return self.commands.prepare_launch_conflict_resolution(
            request_id,
            close_conflicts=close_conflicts,
        )

    def continue_start_after_conflict_resolution(self, request_id: int) -> bool:
        return self.commands.continue_start_after_conflict_resolution(request_id)

    def cancel_start_after_conflict_prompt(self, request_id: int) -> bool:
        return self.commands.cancel_start_after_conflict_prompt(request_id)

    def close_foreign_winws(self, pids: str) -> tuple:
        """Кнопка уведомления «Закрыть другую копию» (winws_runtime.runtime.foreign_winws)."""
        from winws_runtime.runtime.foreign_winws import close

        return close(str(pids or "").split(","))

    def execute_windivert_autofix(self, action: str) -> tuple[bool, str]:
        return self.commands.execute_windivert_autofix(action)

    def install_windows_server_wlanapi(self) -> tuple[bool, str]:
        return self.commands.install_windows_server_wlanapi()


def build_runtime_feature(
    *,
    qt_parent,
    startup_state,
    mark_stop_and_exit_requested,
    state,
    presets_feature,
    profile_feature,
    orchestra_feature,
) -> RuntimeFeature:
    from winws_runtime.health.post_mortem import resolve_unexpected_exit_message
    from winws_runtime.state import LaunchRuntimeService

    return RuntimeFeature(
        qt_parent=qt_parent,
        runtime_service=LaunchRuntimeService(
            state.ui,
            unexpected_exit_diagnoser=resolve_unexpected_exit_message,
        ),
        presets_feature=presets_feature,
        profile_feature=profile_feature,
        ui_state=state.ui,
        orchestra_feature=orchestra_feature,
        startup_state=startup_state,
        mark_stop_and_exit_requested=mark_stop_and_exit_requested,
    )
