from __future__ import annotations


def window_features(features, commands) -> dict:
    """The core as the window sees it: an action is a command, the rest is reading (ui.core_reads)."""
    from orchestra.ui.orchestra_commands import OrchestraCommands
    from telegram_proxy.ui.telegram_commands import TelegramProxyCommands
    from ui import section_commands as section
    from ui.feature_commands import PresetsCommands, ProfileCommands

    return {
        "appearance": section.AppearanceCommands(commands, features.appearance),
        "blockcheck": section.BlockcheckCommands(commands, features.blockcheck),
        "external_actions": section.ExternalCommands(commands, features.external_actions),
        "hosts": section.HostsReads(commands, features.hosts),
        "logs": section.LogsCommands(commands, features.logs),
        "orchestra": OrchestraCommands(commands, features.orchestra),
        "premium": section.PremiumCommands(commands, features.premium),
        "presets": PresetsCommands(commands, features.presets),
        "profile": ProfileCommands(commands, features.profile),
        "runtime": section.RuntimeCommands(commands, features.runtime),
        "telegram_proxy": TelegramProxyCommands(commands, features.telegram_proxy),
        "updater": section.UpdaterCommands(commands, features.updater),
    }


def build_update_services(features, commands, *, request_exit):
    """(check, install) behind the two buttons of the updates page. The install is one for the whole program: «update install» starts it too."""
    from ui.section_commands import UpdateServiceCommands
    from updater.check.service import UpdateCheckService
    from updater.runtime_actions import build_update_runtime_actions

    # Сервисы получают только действия с DPI, а не весь runtime_feature.
    actions = build_update_runtime_actions(features.runtime, request_exit=request_exit)
    check = UpdateCheckService(updater_feature=features.updater, runtime_actions=actions)
    return (
        UpdateServiceCommands(commands, check, "update check"),
        UpdateServiceCommands(commands, features.updater.install_service(actions), "update install"),
    )


def build_window_page_deps_sources(*, features, state, page_actions, launch_control=None, commands=None) -> PageDepsSources:
    from ui.page_deps.common import PageDepsSources

    return PageDepsSources(
        feature_deps=window_features(features, commands),
        ui_state_store=state.ui,
        actions={
            "commands": commands,
            "launch_control": launch_control,
            "notify": page_actions.notify,
            "on_animations_changed": page_actions.on_animations_changed,
            "on_background_preset_changed": page_actions.on_background_preset_changed,
            "on_background_refresh_needed": page_actions.on_background_refresh_needed,
            "on_editor_smooth_scroll_changed": page_actions.on_editor_smooth_scroll_changed,
            "on_opacity_changed": page_actions.on_opacity_changed,
            "on_profile_setup_changed": page_actions.on_profile_setup_changed,
            "on_sidebar_icon_style_changed": page_actions.on_sidebar_icon_style_changed,
            "on_smooth_scroll_changed": page_actions.on_smooth_scroll_changed,
            "on_ui_language_changed": page_actions.on_ui_language_changed,
            "open_custom_dns_server": page_actions.open_custom_dns_server,
            "open_folder": page_actions.open_folder,
            "open_preset_raw_editor": page_actions.open_preset_raw_editor,
            "open_profile_setup": page_actions.open_profile_setup,
            "request_exit": page_actions.request_exit,
            "set_garland_enabled": page_actions.set_garland_enabled,
            "set_snowflakes_enabled": page_actions.set_snowflakes_enabled,
            "set_status": page_actions.set_status,
            "show_active_mode_control_page": page_actions.show_active_mode_control_page,
            "show_page": page_actions.show_page,
            "start_onboarding_tour": page_actions.start_onboarding_tour,
            "update_services": lambda: build_update_services(features, commands, request_exit=page_actions.request_exit),
        },
    )


def attach_window_ui_root(window, *, features, state, page_actions, commands) -> None:
    import time as _time

    from main.runtime_state import log_startup_metric as emit_startup_metric

    t_import = _time.perf_counter()
    from settings.ui.settings_commands import ProgramSettingsCommands
    from ui.look_follow import follow_look
    from ui.ui_root import WindowUiRoot
    from ui.window_bootstrap_runtime import WindowRuntimeBootstrapDeps
    from ui.window_from_commands import serve_window_commands
    from ui.window_state_binder import follow_launch_method

    emit_startup_metric(
        "StartupWindowUiRootImport",
        f"{(_time.perf_counter() - t_import) * 1000:.0f}ms",
    )

    t_construct = _time.perf_counter()
    launch_control = _build_window_launch_control(
        window,
        features=features,
        state=state,
        page_actions=page_actions,
        commands=commands,
    )
    seen = window_features(features, commands)
    runtime_bootstrap_deps = WindowRuntimeBootstrapDeps(
        runtime_feature=seen["runtime"],
        launch_control=launch_control,
        presets_feature=seen["presets"],
        profile_feature=seen["profile"],
        ui_state_store=state.ui,
        notify=page_actions.notify,
        set_status=page_actions.set_status,
        sidebar_expanded_save_worker_factory=ProgramSettingsCommands(commands).create_sidebar_expanded_save_worker,
    )
    follow_launch_method(
        window, state.ui, after_launch_method_changed=page_actions.after_launch_method_changed
    )
    follow_look(window, features.appearance, page_actions)
    serve_window_commands(
        window, commands.dispatcher.core.window, hide_to_tray=features.tray.hide_to_tray, start_tour=page_actions.start_onboarding_tour
    )
    window._ui_root = WindowUiRoot(
        window,
        build_window_page_deps_sources(
            features=features,
            state=state,
            page_actions=page_actions,
            launch_control=launch_control,
            commands=commands,
        ),
        runtime_bootstrap_deps,
    )
    emit_startup_metric(
        "StartupWindowUiRootConstruct",
        f"{(_time.perf_counter() - t_construct) * 1000:.0f}ms",
    )


def _build_window_launch_control(window, *, features, state, page_actions, commands):
    """Пульт пуска/остановки отдаётся ядру; страницы, заголовок и трей получают кнопки, которые дают команды."""
    from app.page_names import PageName
    from ui.command_workers import preset_activate_worker_factory
    from ui.launch_commands import LaunchCommands
    from ui.section_commands import AppearanceCommands
    from settings.ui.settings_commands import ProgramSettingsCommands
    from winws_runtime.launch_control import build_launch_control

    def _stop_conflicting_checks() -> bool:
        from blockcheck.running_checks import stop_given_from_outside
        from ui.window_adapter import send_page_command

        outside = stop_given_from_outside()
        return outside | bool(
            send_page_command(
                window,
                PageName.BLOCKCHECK,
                "stop_runtime_conflicting_checks",
                {"source": "dpi_start"},
                ensure=False,
            )
        )

    core_control = build_launch_control(
        runtime_feature=features.runtime,
        ui_state_store=state.ui,
        stop_conflicting_checks=_stop_conflicting_checks,
        set_status=page_actions.set_status,
        request_exit=page_actions.request_exit,
        parent=window,
    )
    features.runtime.configure_launch_control(core_control)
    launch_commands = LaunchCommands(
        commands=commands,
        launch_control=core_control,
        set_status=page_actions.set_status,
        parent=window,
    )
    features.tray.configure(
        launch_control=launch_commands,
        create_preset_activate_worker=preset_activate_worker_factory(commands),
        toggle_telegram_proxy=lambda: commands.submit("telegram toggle"),
        remember_telegram_proxy=lambda running: commands.peek("telegram remember", "on" if running else "off"),
        create_opacity_save_worker=lambda value: AppearanceCommands(commands, features.appearance).create_appearance_save_worker(
            0, action="window_opacity", value=int(value)
        ),
        set_discord_restart=lambda enabled: ProgramSettingsCommands(commands).save_program_setting("discord_restart", bool(enabled)),
    )
    return launch_commands


__all__ = ["attach_window_ui_root", "build_window_page_deps_sources"]
