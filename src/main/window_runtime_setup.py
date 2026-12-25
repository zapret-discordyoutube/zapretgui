from __future__ import annotations

import time as _time

from main.runtime_state import log_startup_metric as emit_startup_metric
from main.window_lifecycle_setup import attach_window_lifecycle, restore_window_geometry
from main.window_notifications_setup import attach_window_notifications
from main.window_page_deps_setup import attach_window_ui_root
from main.window_startup_setup import attach_startup_deps_to_window
from main.window_startup_signal_setup import (
    connect_window_startup_signals,
    start_window_deferred_init,
)


def attach_app_runtime_to_window(window, app_runtime, *, page_actions_factory) -> None:
    from ui.given_commands import use_commands

    features = app_runtime.features
    use_commands(app_runtime.commands)
    if hasattr(window, "bind_status_message_sink"):
        window.bind_status_message_sink(app_runtime.state.ui.set_last_status_message)
    if hasattr(window, "bind_open_folder_worker_factory"):
        window.bind_open_folder_worker_factory(create_open_folder_worker)
    attach_window_lifecycle(window, features)
    attach_window_notifications(window, features)
    t_page_actions = _time.perf_counter()
    page_actions = page_actions_factory(window)
    emit_startup_metric(
        "StartupWindowInitPageActions",
        f"{(_time.perf_counter() - t_page_actions) * 1000:.0f}ms",
    )
    t_startup_deps = _time.perf_counter()
    startup_runtime = attach_startup_deps_to_window(window, features)
    emit_startup_metric(
        "StartupWindowInitStartupDeps",
        f"{(_time.perf_counter() - t_startup_deps) * 1000:.0f}ms",
    )
    t_ui_root = _time.perf_counter()
    attach_window_ui_root(
        window,
        features=features,
        state=app_runtime.state,
        page_actions=page_actions,
        commands=app_runtime.commands,
    )
    emit_startup_metric(
        "StartupWindowInitUiRootAttach",
        f"{(_time.perf_counter() - t_ui_root) * 1000:.0f}ms",
    )
    restore_window_geometry(window)
    connect_window_startup_signals(
        window,
        continue_startup=startup_runtime.continue_deferred_init,
    )
    # Окно здесь не показывается: его показывает _deferred_init, когда
    # содержимое уже собрано (см. main/startup_contract.md).
    start_window_deferred_init(window)


def create_open_folder_worker(*, parent=None):
    from ui.given_commands import ask
    from main.window_action_workers import WindowOpenFolderWorker

    return WindowOpenFolderWorker(open_program_folder=lambda: ask("open", "folder"), parent=parent)


__all__ = ["attach_app_runtime_to_window"]
