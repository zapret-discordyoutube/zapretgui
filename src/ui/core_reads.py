"""What the window may take from the core without a command: only to read, to listen and to word a text.

The adapters (ui.section_commands and its neighbours) let through the names of READS. INSIDE is what a feature has for the program
itself: the start, the commands, the background tasks; the window asking for one of them is an error. A new public name of a feature
must be put into one of the two or become a command: app.architecture_checks.check_core_reads.
"""

from __future__ import annotations


def _names(text: str) -> frozenset[str]:
    return frozenset(text.split())


READS: dict[str, frozenset[str]] = {
    "profile": _names("""
        list_profiles get_cached_profile_list peek_cached_profile_list warm_profile_list warm_profile_strategy_usage
        list_preset_order_profiles count_enabled_profiles get_enabled_profile_count_snapshot get_enabled_profile_icons_snapshot
        get_profile_strategy_display_state get_profile_selection_details get_profile_setup get_profile_list_file_editor_state
        validate_profile_list_file_text get_preset_program_rule get_additional_settings_state get_wssize_enabled get_debug_log_enabled
        load_fakes_catalog
    """),
    "presets": _names("""
        list_preset_manifests warm_preset_list_metadata_cache get_cached_preset_list_metadata peek_cached_preset_list_metadata
        read_single_preset_list_metadata preset_differs_from_builtin_by_file_name get_preset_manifest_by_file_name
        get_preset_source_path_by_file_name get_selected_source_preset_manifest get_selected_source_preset_file_name
        get_stored_source_preset_file_name is_selected_source_preset_file get_selected_source_preset_display get_selected_source_path
        get_selection_state get_user_presets_dir get_selected_raw_preset_name get_selected_raw_preset_file_name load_preset_folder_state
        read_preset_source_by_file_name read_selected_preset_source get_launch_snapshot get_preset_remote_binding
        get_preset_remote_bindings connect_preset_signals
    """),
    "blockcheck": _names("""
        build_selection_state build_protocol_ui_plan build_udp_scope_hint_plan build_quick_target_menu_plan plan_scan_start
        count_resumable_strategies build_running_interaction_plan build_idle_interaction_plan build_progress_plan
        build_result_presentation build_apply_success_plan build_apply_error_plan build_language_plan build_support_context
        build_support_success_plan build_support_error_plan load_geo_sites load_page_initial_state load_past_blockcheck_report
        read_strategy_preset_text check_dns_servers finalize_scan_report make_blockcheck_report_path save_blockcheck_report
        remember_blockcheck_run start_strategy_scan_run_log append_strategy_scan_run_log close_strategy_scan_run_log profile_feature
    """),
    "updater": _names("""
        current_update_check_snapshot subscribe_update_check is_auto_update_enabled is_share_updates_lan is_share_updates_internet
        sharing_activity get_update_skipped_version update_busy_reason
    """),
    "logs": _names("""
        get_current_log_file list_logs build_stats warm_page_data_cache consume_warmed_page_data get_orchestra_log_path is_same_log_file
        build_file_read_plan build_support_feedback build_support_error_feedback build_stats_text_plan run_runtime_init
        start_live_log_source start_log_file_reader stop_log_source reports_code reports_enabled
    """),
    "premium": _names("""
        subscribe_status_checks is_checker_ready read_device_info_snapshot consume_warmed_page_data warm_page_data_cache apply_local_reset
    """),
    "telegram_proxy": _names("""
        is_running status_label connect_status_changed has_pending_settings_saves add_settings_flushed_listener
        remove_settings_flushed_listener get_proxy_manager get_start_config build_upstream_config load_page_initial_state
        check_relay_http get_cloudflare_dns_records_text get_cloudflare_worker_code get_fake_tls_nginx_config
        build_diagnostics_start_plan build_diagnostics_poll_plan build_diagnostics_finish_plan append_log_line consume_auto_deeplink_request
    """),
    "orchestra": _names("runner ensure_runner is_running"),
    "orchestra_service": _names("version home_summary home_check logs_folder"),
    "appearance": _names("follow"),
    "external_actions": _names(""),
    "runtime": _names("""
        is_running is_any_running is_available snapshot shutdown_sync_from_worker configure_runtime_ui_bridge
    """),
    "hosts": _names("load_geo_sites load_geo_services_for_site_list load_geo_services_for_name"),
}
INSIDE: dict[str, frozenset[str]] = {
    "profile": _names("""
        apply_strategy_to_profile set_profile_enabled delete_profile duplicate_profile edit_selected_preset set_profile_filter_kind
        set_current_strategy_state
    """),
    "presets": _names("""
        create attach_profile_feature choose_preset select_preset select_profile refresh_preset_summary save_selected_preset_source
        migrate_user_presets_to_save_contract refresh_outdated_builtin_overrides refresh_profile_strategy_summary_in_store
        refresh_launch_summary_in_store
    """),
    "blockcheck": _names("presets_feature"),
    "updater": _names("""
        install_service check_coordinator begin_update_check finish_update_check note_auto_install_failed note_auto_install_missed
        auto_install_allowed startup_whats_new mark_whats_new_seen mark_update_app_ready check_installation_integrity repair_installation
        run_startup_update_check
    """),
    "logs": _names("open_logs_folder"),
    "premium": _names("expect_payment prepare_subscription initialize_subscription cleanup_subscription ensure_checker_ready reset_premium_storage"),
    "telegram_proxy": _names("start_proxy_if_enabled_async set_enabled save_settings_action run_telegram_hosts_action start_now stop_now cleanup"),
    "orchestra": _names("stop_runner"),
    "orchestra_service": _names(""),
    "appearance": _names("tell_followers"),
    "external_actions": _names(""),
    "runtime": _names("""
        cancel_start_after_conflict_prompt cleanup_process_monitor cleanup_threads close_foreign_winws commands configure_installation_repair
        configure_launch_control configure_notifications continue_start_after_conflict_resolution current_process_pid dependencies events
        execute_windivert_autofix handle_launch_method_changed init_core_startup init_launch_runtime init_launch_runtime_api
        init_process_monitor install_windows_server_wlanapi launch_control lifecycle mark_stop_and_exit_requested objects orchestra_feature
        prepare_launch_conflict_resolution presets_feature profile_feature qt_parent restart resume_start_after_conflict_resolution
        runtime_service shutdown_sync start start_autostart startup_state stop stop_and_exit switch_preset
        transition_pipeline_in_progress ui_port ui_state
    """),
    "hosts": _names("""
        refresh_applied_selection check_addresses retry_silent_profiles warm_page_data_cache peek_page_snapshot get_hosts_path_str load_page_snapshot
        apply_hosts_changes recheck_applied open_hosts_file restore_hosts_permissions load_hosts_text save_hosts_text
    """),
}


def refuse_inside(section: str, name: str) -> None:
    if name in INSIDE.get(section, ()):
        raise AttributeError(f"{section}.{name}: окно не вызывает это само, дайте команду (src/cli/commands)")


__all__ = ["INSIDE", "READS", "refuse_inside"]
