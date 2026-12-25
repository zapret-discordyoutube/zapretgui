from __future__ import annotations

from blockcheck.strategy_scan_state import (
    STRATEGY_ZAPRET_FAILED,
    STRATEGY_ZAPRET_OTHER_METHOD,
    STRATEGY_ZAPRET_RESTARTING,
    STRATEGY_ZAPRET_STARTED,
)
from app.page_names import PageName
from dns.ui.dns_commands import DnsCommands
from hosts.ui.hosts_commands import HostsCommands
from orchestra.ui.orchestra_commands import OrchestraCommands
from settings.ui.settings_commands import DpiSettingsCommands, ProgramSettingsCommands
from telegram_proxy.ui.telegram_commands import TelegramProxyCommands
from ui.section_commands import BlockcheckCommands, FakesCommands, LogsCommands, PremiumCommands, UpdaterCommands
from ui.page_deps.types import (
    CustomDnsServerPageDeps,
    DnsPageDeps,
    FakesPageDeps,
    HostsFilePageDeps,
    SharingActivityPageDeps,
    HostsPageDeps,
    PremiumPageDeps,
    UpdateRuntimeActions,
)


def build_dpi_settings_page_kwargs(
    *,
    page_name: PageName,
    commands,
    set_status,
) -> dict:
    _ = page_name
    return {
        "dpi_settings_feature": DpiSettingsCommands(commands),
        "set_status": set_status,
    }


def build_network_page_kwargs(
    *, page_name: PageName, commands, external_actions_feature, open_custom_dns_server
) -> dict:
    _ = page_name
    return {
        "deps": DnsPageDeps(
            dns_feature=DnsCommands(commands),
            open_custom_server=open_custom_dns_server,
            create_open_url_worker=external_actions_feature.create_open_url_worker,
        ),
    }


def build_custom_dns_server_page_kwargs(*, page_name: PageName, commands, show_page) -> dict:
    _ = page_name
    return {
        "deps": CustomDnsServerPageDeps(
            dns_feature=DnsCommands(commands),
            open_dns_page=lambda: show_page(PageName.NETWORK, up=True),
        ),
    }


def build_hosts_page_kwargs(*, page_name: PageName, commands, show_page) -> dict:
    _ = page_name
    return {
        "deps": HostsPageDeps(
            hosts_feature=HostsCommands(commands),
            open_file_page=lambda: show_page(PageName.HOSTS_FILE, allow_internal=True),
        ),
    }


def build_hosts_file_page_kwargs(*, page_name: PageName, commands, show_page) -> dict:
    _ = page_name
    return {
        "deps": HostsFilePageDeps(
            hosts_feature=HostsCommands(commands),
            open_hosts_page=lambda: show_page(PageName.HOSTS, up=True),
        ),
    }


def build_sharing_activity_page_kwargs(*, page_name: PageName, updater_feature, commands, show_page) -> dict:
    _ = page_name
    return {
        "deps": SharingActivityPageDeps(
            updater_feature=UpdaterCommands(commands, updater_feature),
            open_servers_page=lambda: show_page(PageName.SERVERS, up=True),
        ),
    }


def build_fakes_page_kwargs(*, page_name: PageName, commands, external_actions_feature, show_page) -> dict:
    _ = page_name
    fakes = FakesCommands(commands)

    def _create_open_folder_worker(request_id: int, *, parent=None):
        return external_actions_feature.create_external_action_worker(
            request_id,
            action_name="open_user_fakes_folder",
            action_fn=fakes.open_user_fakes_folder,
            parent=parent,
        )

    return {
        "deps": FakesPageDeps(
            create_snapshot_worker=fakes.create_snapshot_worker,
            create_import_worker=fakes.create_import_worker,
            create_delete_worker=fakes.create_delete_worker,
            create_open_folder_worker=_create_open_folder_worker,
            open_control_page=lambda: show_page(PageName.ZAPRET2_MODE_CONTROL, up=True),
        ),
    }


def build_premium_page_kwargs(*, page_name: PageName, premium_feature, commands, ui_state_store) -> dict:
    _ = page_name
    return {
        "deps": PremiumPageDeps(
            premium_feature=PremiumCommands(commands, premium_feature),
            subscription_state_store=ui_state_store,
        ),
    }


def build_winws_log_analyzer_page_kwargs(*, page_name: PageName) -> dict:
    _ = page_name
    # Страница самодостаточна: путь к папке логов берёт из единого APPLICATION_PATHS.
    return {}


def build_support_page_kwargs(*, page_name: PageName, external_actions_feature) -> dict:
    _ = page_name

    def _create_support_open_action_worker(request_id: int, *, action_name: str, parent=None):
        import about.commands as about_commands

        actions = {
            "discussions": about_commands.open_support_discussions,
            "telegram": lambda: about_commands.open_telegram("zaprethelp"),
            "discord": lambda: about_commands.open_discord("https://discord.gg/kkcBDG2uws"),
        }
        return external_actions_feature.create_external_action_worker(
            request_id,
            action_name=action_name,
            action_fn=actions[str(action_name or "").strip()],
            parent=parent,
        )

    return {
        "create_open_action_worker": _create_support_open_action_worker,
    }


def build_autostart_page_kwargs(*, page_name: PageName, autostart_feature, show_page, notify, ui_state_store) -> dict:
    _ = page_name
    return {
        "autostart_feature": autostart_feature,
        "open_dpi_settings": lambda: show_page(PageName.DPI_SETTINGS),
        "notify": notify,
        "ui_state_store": ui_state_store,
    }


def build_appearance_page_kwargs(
    *,
    page_name: PageName,
    appearance_feature,
    set_garland_enabled,
    set_snowflakes_enabled,
    on_background_refresh_needed,
    on_background_preset_changed,
    on_opacity_changed,
    on_animations_changed,
    on_smooth_scroll_changed,
    on_editor_smooth_scroll_changed,
    on_ui_language_changed,
    on_sidebar_icon_style_changed,
    ui_state_store,
) -> dict:
    _ = page_name
    return {
        "on_garland_changed": set_garland_enabled,
        "on_snowflakes_changed": set_snowflakes_enabled,
        "on_background_refresh_needed": on_background_refresh_needed,
        "on_background_preset_changed": on_background_preset_changed,
        "on_opacity_changed": on_opacity_changed,
        "on_animations_changed": on_animations_changed,
        "on_smooth_scroll_changed": on_smooth_scroll_changed,
        "on_editor_smooth_scroll_changed": on_editor_smooth_scroll_changed,
        "on_ui_language_changed": on_ui_language_changed,
        "on_sidebar_icon_style_changed": on_sidebar_icon_style_changed,
        "appearance_feature": appearance_feature,
        "ui_state_store": ui_state_store,
    }


def build_about_page_kwargs(
    *,
    page_name: PageName,
    external_actions_feature,
    updater_feature,
    show_page,
    ui_state_store,
) -> dict:
    _ = page_name

    def _open_whats_new(parent, *, language: str = "ru") -> None:
        from config.build_info import APP_VERSION
        from updater.ui.update_dialog import open_whats_new_window

        open_whats_new_window(
            parent,
            updater_feature=updater_feature,
            version=APP_VERSION,
            language=language,
        )

    def _create_about_open_action_worker(request_id: int, *, action_name: str, parent=None):
        import about.commands as about_commands
        from config.urls import ANDROID_URL, GIT_REPO_URL, KVN_REPO_URL

        actions = {
            # «Справка»: научиться
            "forum_for_beginners": about_commands.open_docs_home,
            "youtube_course": lambda: about_commands.open_link(
                "https://www.youtube.com/playlist?list=PLa6yzOvgEWW0F1PL0D8pOPI8lD_rfLL1s"
            ),
            "android_guide": lambda: about_commands.open_link(ANDROID_URL),
            # «Справка»: спросить
            "chats_folder": lambda: about_commands.open_telegram_folder("xjPs164MI7AxZWE6"),
            "support_telegram": lambda: about_commands.open_telegram("zaprethelp"),
            "support_discord": lambda: about_commands.open_discord("https://discord.gg/kkcBDG2uws"),
            "support_discussions": about_commands.open_support_discussions,
            # «Справка»: следить за новостями
            "links_channel": lambda: about_commands.open_telegram("runetvpnyoutubediscord"),
            "telegram_news": lambda: about_commands.open_telegram("bypassblock"),
            "mastodon": lambda: about_commands.open_link("https://mastodon.social/@zapret"),
            "bastyon": lambda: about_commands.open_link("https://bastyon.com/zapretgui"),
            "source_code": lambda: about_commands.open_github(GIT_REPO_URL),
            # Zapret KVN
            "kvn_channel": lambda: about_commands.open_telegram("vpndiscordyooutube"),
            "kvn_bot": lambda: about_commands.open_telegram(
                "zapretvpns_bot", start="gui_about_kvn"
            ),
            "kvn_github": lambda: about_commands.open_github(KVN_REPO_URL),
        }
        return external_actions_feature.create_external_action_worker(
            request_id,
            action_name=action_name,
            action_fn=actions[str(action_name or "").strip()],
            parent=parent,
        )

    return {
        "open_premium": lambda: show_page(PageName.PREMIUM),
        "open_updates": lambda: show_page(PageName.SERVERS, allow_internal=True),
        "open_whats_new": _open_whats_new,
        "create_open_action_worker": _create_about_open_action_worker,
        "ui_state_store": ui_state_store,
    }


def build_servers_page_kwargs(
    *,
    page_name: PageName,
    runtime_feature,
    updater_feature,
    external_actions_feature,
    commands,
    show_page,
    request_exit,
) -> dict:
    _ = page_name
    from updater.check.service import UpdateCheckService
    from updater.download.service import UpdateInstallService

    def _mark_runtime_stopped_after_update() -> None:
        runtime_service = runtime_feature.objects.runtime_service
        if runtime_service is not None:
            runtime_service.mark_stopped(clear_error=True)

    def _create_changelog_link_open_worker(request_id: int, *, url: str, parent=None):
        return external_actions_feature.create_open_url_worker(
            request_id,
            url=url,
            parent=parent,
        )

    runtime_actions = UpdateRuntimeActions(
        is_any_running=runtime_feature.is_any_running,
        # Остановки обновлятора идут из фоновых потоков, поэтому runtime-state
        # (и UI-подписчиков) обновляет GUI-поток, а не фоновый поток.
        shutdown_sync=runtime_feature.shutdown_sync_from_worker,
        is_available=runtime_feature.is_available,
        restart=runtime_feature.restart,
        mark_stopped=_mark_runtime_stopped_after_update,
        request_exit=request_exit,
    )

    return {
        "updater_feature": UpdaterCommands(commands, updater_feature),
        # Сервисы получают только действия с DPI, а не весь runtime_feature.
        "check_service": UpdateCheckService(
            updater_feature=updater_feature,
            runtime_actions=runtime_actions,
        ),
        "install_service": UpdateInstallService(
            runtime_actions=runtime_actions,
            # Вызывается из фонового потока установки: запись в настройки там допустима.
            note_failure=updater_feature.note_auto_install_missed,
        ),
        "open_about": lambda: show_page(PageName.ABOUT, up=True),
        "open_activity": lambda: show_page(PageName.SHARING_ACTIVITY, allow_internal=True),
        "create_changelog_link_open_worker": _create_changelog_link_open_worker,
    }


def build_blockcheck_page_kwargs(
    *,
    page_name: PageName,
    blockcheck_feature,
    commands,
    runtime_feature,
    presets_feature=None,
    show_page=None,
    notify=None,
) -> dict:
    _ = page_name
    blockcheck_commands = BlockcheckCommands(commands, blockcheck_feature)

    def _create_strategy_scan_worker(**kwargs):
        # Сканер выполняет pre/post-scan cleanup в своём QThread, поэтому получает
        # worker-вариант остановки: runtime-state и UI-подписчиков обновляет GUI-поток.
        worker = blockcheck_commands.create_strategy_scan_worker(
            **kwargs,
            shutdown_sync=runtime_feature.shutdown_sync_from_worker,
        )
        # Подбор останавливает Zapret на время замеров. Если он работал,
        # окно запустит его снова, когда подбор закончится.
        worker.set_runtime_restore(was_running=runtime_feature.is_running(), restore=runtime_feature.start)
        return worker

    def _create_geo_sites_worker(request_id: int, *, parent=None):
        # Гео-сайты каталога hosts: подбор предупреждает, что им нужна не стратегия.
        return blockcheck_feature.create_geo_sites_worker(request_id, parent=parent)

    def _ensure_zapret_for_strategy() -> str:
        """После «Применить»: чтобы найденная стратегия заработала сразу.

        Стратегия пишется в пресет Zapret 2. Работающий Zapret сам перезапустится с
        изменённым пресетом; выключенный запускается здесь — человек явно нажал
        «Применить». Другой способ запуска не трогаем, а говорим об этом.
        """
        from settings.dpi.launch_method import get_current_launch_method
        from settings.mode import ZAPRET2_MODE

        if get_current_launch_method(default="") != ZAPRET2_MODE:
            return STRATEGY_ZAPRET_OTHER_METHOD
        if runtime_feature.is_running():
            return STRATEGY_ZAPRET_RESTARTING
        return STRATEGY_ZAPRET_STARTED if runtime_feature.start() else STRATEGY_ZAPRET_FAILED

    def _activate_preset(file_name: str) -> tuple[bool, str]:
        """Кнопка исправления видео в итоге: перейти на встроенный пресет Zapret 2.

        Если сейчас выбран пресет «(game filter)», берётся такой же вариант нового пресета:
        человек не теряет игровой фильтр. Работающий Zapret сам перезапустится с новым пресетом.
        """
        from settings.mode import ZAPRET2_MODE

        if presets_feature is None:
            return False, ""
        name = str(file_name or "").strip()
        current = str(presets_feature.get_selected_source_preset_file_name(ZAPRET2_MODE) or "")
        if "(game filter)" in current and name.endswith(".txt") and "(game filter)" not in name:
            name = f"{name[:-4]} (game filter).txt"
        presets_feature.activate_preset_file(ZAPRET2_MODE, name)
        return True, name[:-4] if name.endswith(".txt") else name

    return {
        "blockcheck_feature": blockcheck_commands,
        "dns_feature": DnsCommands(commands),
        # Кнопка «Включить пресет без QUIC» у строки итога про видео YouTube.
        "activate_preset": _activate_preset if presets_feature is not None else None,
        # Уведомления окна с кнопками: проверка после «Применить» предлагает исправить найденное.
        "notify": notify,
        "create_strategy_scan_worker": _create_strategy_scan_worker,
        "create_geo_sites_worker": _create_geo_sites_worker,
        "ensure_zapret_for_strategy": _ensure_zapret_for_strategy,
        # После «Применить» подбор ждёт запуска Zapret, чтобы проверить сайт через пресет.
        "zapret_is_running": runtime_feature.is_running,
        # Кнопка «Запустить Zapret» у проблем итога запускает выбранный способ запуска.
        "start_zapret": runtime_feature.start,
        # «С обходом и без»: Zapret выключается на вторую проверку и возвращается, как был.
        "stop_zapret": runtime_feature.stop,
        # «Поймали провайдера на подмене DNS» → кнопка ведёт на «Настройка DNS».
        "open_dns_settings": (lambda: show_page(PageName.NETWORK)) if show_page is not None else None,
    }


def build_logs_page_kwargs(*, page_name: PageName, logs_feature, orchestra_feature, commands) -> dict:
    _ = page_name
    return {
        "logs_feature": LogsCommands(commands, logs_feature),
        "orchestra_feature": OrchestraCommands(commands, orchestra_feature),
    }


def build_telegram_proxy_page_kwargs(
    *,
    page_name: PageName,
    runtime_feature,
    telegram_proxy_feature,
    commands,
    show_page,
) -> dict:
    _ = page_name

    def _get_zapret_running() -> bool:
        return bool(runtime_feature.is_running())

    return {
        "telegram_proxy_feature": TelegramProxyCommands(commands, telegram_proxy_feature),
        "get_zapret_running": _get_zapret_running,
        "open_advanced_settings": lambda: show_page(PageName.TELEGRAM_PROXY_ADVANCED, allow_internal=True),
    }


def build_telegram_proxy_advanced_page_kwargs(*, page_name: PageName, telegram_proxy_feature, commands, show_page) -> dict:
    _ = page_name
    return {
        "telegram_proxy_feature": TelegramProxyCommands(commands, telegram_proxy_feature),
        "open_telegram_proxy": lambda: show_page(PageName.TELEGRAM_PROXY, up=True),
    }


def build_orchestra_page_kwargs(*, page_name: PageName, orchestra_feature, runtime_feature, launch_control, commands) -> dict:
    _ = page_name

    def _is_runtime_running() -> bool:
        return bool(runtime_feature.is_running())

    return {
        "orchestra_feature": OrchestraCommands(commands, orchestra_feature),
        "is_runtime_running": _is_runtime_running,
        "launch_control": launch_control,
    }


def build_orchestra_sites_page_kwargs(*, page_name: PageName, orchestra_feature, commands) -> dict:
    _ = page_name

    return {
        "orchestra_feature": OrchestraCommands(commands, orchestra_feature),
    }


def build_orchestra_settings_page_kwargs(*, page_name: PageName, orchestra_feature, commands=None) -> dict:
    kwargs = {"orchestra_feature": OrchestraCommands(commands, orchestra_feature)}
    if page_name == PageName.ORCHESTRA_SETTINGS:
        # запуск, трей, Discord и Windows — настройки программы, а не режима: в режиме оркестратора они здесь
        kwargs["program_settings_feature"] = ProgramSettingsCommands(commands)
    return kwargs


__all__ = [
    "build_about_page_kwargs",
    "build_appearance_page_kwargs",
    "build_autostart_page_kwargs",
    "build_blockcheck_page_kwargs",
    "build_custom_dns_server_page_kwargs",
    "build_dpi_settings_page_kwargs",
    "build_fakes_page_kwargs",
    "build_hosts_file_page_kwargs",
    "build_sharing_activity_page_kwargs",
    "build_hosts_page_kwargs",
    "build_logs_page_kwargs",
    "build_network_page_kwargs",
    "build_orchestra_page_kwargs",
    "build_orchestra_settings_page_kwargs",
    "build_orchestra_sites_page_kwargs",
    "build_premium_page_kwargs",
    "build_servers_page_kwargs",
    "build_winws_log_analyzer_page_kwargs",
    "build_support_page_kwargs",
    "build_telegram_proxy_advanced_page_kwargs",
    "build_telegram_proxy_page_kwargs",
]
