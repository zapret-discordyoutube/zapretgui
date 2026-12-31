from __future__ import annotations

from typing import Any

from settings.mode import (
    ALL_LAUNCH_METHODS,
    DEFAULT_LAUNCH_METHOD,
    SELECTED_SOURCE_PRESET_FILE_NAME_KEY_WINWS1,
    SELECTED_SOURCE_PRESET_FILE_NAME_KEY_WINWS2,
)

# Пользовательское состояние живёт в <root>/user; установщик этот каталог не трогает.
SETTINGS_DIR_NAME = "user"
SETTINGS_DATABASE_FILE_NAME = "settings.sqlite3"
SETTINGS_VERSION = 1

DEFAULT_WINDOW_OPACITY = 100
DEFAULT_TINTED_INTENSITY = 15
MAX_TINTED_INTENSITY = 100
DEFAULT_TG_PROXY_HOST = "0.0.0.0"
DEFAULT_TG_PROXY_PORT = 1353
DEFAULT_TG_PROXY_UPSTREAM_PORT = 1080

VALID_LAUNCH_METHODS = ALL_LAUNCH_METHODS
VALID_DISPLAY_MODES = frozenset({"dark", "light", "system"})
VALID_UI_LANGUAGES = frozenset({"ru", "en"})
VALID_BACKGROUND_PRESETS = frozenset({"standard", "amoled", "rkn_chan"})
VALID_SIDEBAR_ICON_STYLES = frozenset({"standard", "windows11_fluent"})
VALID_TG_PROXY_MODES = frozenset({"socks5", "mtproxy"})
VALID_TG_PROXY_UPSTREAM_MODES = frozenset({"fallback", "always"})
TRAY_CLOSE_MODE_MINIMIZE_AND_CLOSE = "minimize_and_close"
TRAY_CLOSE_MODE_MINIMIZE_ONLY = "minimize_only"
TRAY_CLOSE_MODE_NORMAL = "normal"
VALID_TRAY_CLOSE_MODES = frozenset(
    {
        TRAY_CLOSE_MODE_MINIMIZE_AND_CLOSE,
        TRAY_CLOSE_MODE_MINIMIZE_ONLY,
        TRAY_CLOSE_MODE_NORMAL,
    }
)
# Сколько прошлых проверок сети помнит программа.
CHECK_HISTORY_LIMIT = 50
# История вкладок «Проверка домена» и «DNS подмена»: свои списки, короче общего.
TAB_HISTORY_LIMIT = 20
TAB_HISTORY_KEYS = ("domain_history", "dns_history", "servers_history")
# Ограничения на одну запись истории: настройки читаются целиком, раздувать их нельзя.
CHECK_HISTORY_TEXT_LIMIT = 400
# Журнал исправлений видео YouTube (diagnostics.video_fix_journal): что нажимали и помогло ли.
VIDEO_FIX_JOURNAL_LIMIT = 30
VIDEO_FIX_ACTIONS = frozenset({"youtube_block_caches", "youtube_unblock_caches", "youtube_preset"})
VIDEO_FIX_VERDICTS = frozenset({"", "helped", "worse", "same"})
CHECK_HISTORY_PROBLEMS_LIMIT = 12
CHECK_HISTORY_STATES_LIMIT = 80
CHECK_HISTORY_LEVELS = frozenset({"ok", "warn", "fail", "unknown"})
# Работал ли Zapret во время проверки; пусто — узнать не удалось.
CHECK_HISTORY_ZAPRET = frozenset({"on", "off", ""})

ORCHESTRA_ASKEYS = (
    "tls",
    "http",
    "quic",
    "discord",
    "wireguard",
    "mtproto",
    "dns",
    "stun",
    "unknown",
)


def default_program() -> dict[str, Any]:
    return {
        "dpi_autostart": True,
        "gui_autostart_enabled": False,
        "strategy_launch_method": DEFAULT_LAUNCH_METHOD,
        SELECTED_SOURCE_PRESET_FILE_NAME_KEY_WINWS1: "",
        SELECTED_SOURCE_PRESET_FILE_NAME_KEY_WINWS2: "",
        "auto_update_enabled": True,
        # Автоотчёты (reports): итоги подбора стратегий, ошибки и журналы уходят на сервер проекта, сервер отдаёт
        # подсказки стратегий для провайдера. Включено сразу (владелец 2026-12-21).
        "reports_enabled": True,
        # Отдавать файлы обновления другим компьютерам в той же домашней/рабочей
        # сети (zapret_update.share_*). По интернету не раздаётся.
        "share_updates_lan": True,
        # Раздача и забор файлов обновления через интернет: открывает порт на роутере и показывает
        # адрес соседям, поэтому включается только самим человеком.
        "share_updates_internet": False,
        "discord_auto_restart": True,
        "max_blocked": False,
        "russian_state_media_blocked": False,
        "defender_disabled": False,
        # Версия прошлого запуска: по её смене видно первый старт после
        # обновления — именно там нужна полная проверка целостности.
        "last_seen_version": "",
    }


def default_window() -> dict[str, Any]:
    return {
        "x": None,
        "y": None,
        "width": None,
        "height": None,
        "maximized": False,
        "opacity": DEFAULT_WINDOW_OPACITY,
        "tray_close_mode": TRAY_CLOSE_MODE_NORMAL,
    }


def default_appearance() -> dict[str, Any]:
    return {
        "display_mode": "dark",
        "ui_language": "ru",
        "accent_color": None,
        "follow_windows_accent": False,
        "tinted_background": False,
        "tinted_background_intensity": DEFAULT_TINTED_INTENSITY,
        "background_preset": "standard",
        "rkn_background": None,
        "animations_enabled": False,
        "smooth_scroll_enabled": False,
        "editor_smooth_scroll_enabled": False,
        # Наши лёгкие анимации (логотип, точка статуса, сводка, кнопки)
        # включены по умолчанию и не зависят от анимаций WinUI.
        "live_animations_enabled": True,
        "sidebar_icon_style": "standard",
        "garland_enabled": False,
        "snowflakes_enabled": False,
        # Premium-оформление человека, чей тариф закончился («фон|гирлянда|снежинки»): вернётся после оплаты.
        "hidden_premium_look": "",
        "selected_theme": "",
    }


def default_warnings() -> dict[str, Any]:
    return {
        "tray_hint_shown": False,
        "disable_telega_warning": False,
        "disable_kaspersky_warning": False,
        "isp_dns_info_shown": False,
        "tg_proxy_deeplink_done": False,
        "onboarding_tour_done": False,
        # Пояснение «перетаскивание в списке профилей не меняет порядок в
        # пресете» уже показано.
        "profile_display_order_hint_shown": False,
    }


def default_telegram_proxy() -> dict[str, Any]:
    return {
        "enabled": True,
        "host": DEFAULT_TG_PROXY_HOST,
        # Старые установки хранили 127.0.0.1 как значение по умолчанию; один раз (2026-11-04)
        # их переводят на 0.0.0.0, дальше выбор пользователя не трогают.
        "lan_default_applied": True,
        "port": DEFAULT_TG_PROXY_PORT,
        "mode": "mtproxy",
        "upstream_enabled": True,
        "upstream_host": "",
        "upstream_port": DEFAULT_TG_PROXY_UPSTREAM_PORT,
        "upstream_preset_id": "",
        "upstream_mode": "fallback",
        "upstream_udp_enabled": False,
        "upstream_user": "",
        "upstream_pass": "",
        "cloudflare_enabled": False,
        "cloudflare_domains": [],
        "cloudflare_worker_enabled": False,
        "cloudflare_worker_domains": [],
        "mtproxy_secret": "",
        "dc_ip": [],
        "pool_size": 4,
        "buffer_kb": 256,
        "fake_tls_domain": "",
        "proxy_protocol": False,
        "auto_deeplink": True,
    }


def default_dns() -> dict[str, Any]:
    return {
        "custom_servers": [],
        # Переключатель «Шифровать DNS (DoH)» (dns.doh_switch): включён — серверы с DoH ставятся шифрованно.
        "doh_enabled": True,
        # Адрес своего сервера Zapret DNS, узнанный по имени и проверенный (dns.zapret_dns_server):
        # ipv4 — нынешний (пусто — встроенный из config.zapret_dns), former_ipv4 — прежние узнанные,
        # с них переводятся адаптеры; checked_at — время UNIX прошлого удачного вопроса;
        # relay_ipv4 — адрес посредника, узнанный у самого сервера (пусто — не узнан или выключен).
        "zapret_dns_server": {"ipv4": [], "former_ipv4": [], "checked_at": 0.0, "relay_ipv4": []},
        # Адреса чужих серверов, которые программа сама узнаёт по имени DoH (dns.provider_addresses):
        # {название плитки: {"ipv4": нынешние, "former_ipv4": прежние, "checked_at": время UNIX}}.
        "learned_servers": {},
        # Запасной DNS, пока Zapret DNS молчит (dns.spare): включён ли; какой сервер программа поставила вместо него
        # («auto» — автоматический), на какие адаптеры (GUID) и когда; returned_at — когда Zapret DNS вернулся.
        "spare_enabled": True,
        "spare": {"server": "", "adapters": [], "since": 0.0, "returned_at": 0.0},
        "engine_upgrade": "",
        "engine_lost": [],
    }


def default_hosts() -> dict[str, Any]:
    return {
        "active_domains": [],
        "selection": {},
        # Адреса, которые программа сама проверила на этом компьютере (hosts.address_engine):
        # какие из адресов каталога и свежих адресов сейчас отвечают и в каком порядке их писать.
        "engine": {"catalog": "", "checked_at": "", "suspects": [], "services": {}, "pool": {}},
        "health": {},
    }


def default_ui_state() -> dict[str, Any]:
    return {
        "sidebar_expanded": True,
    }


def default_profile_strategy_state() -> dict[str, Any]:
    return {
        "version": 1,
        "profiles": {},
    }


def default_user_profiles() -> dict[str, Any]:
    return {
        "version": 1,
        "profiles": {},
    }


def default_user_fakes() -> dict[str, Any]:
    # Свои фейки пользователя: имя blob-а -> файл в user/fakes/ и описание.
    return {
        "version": 1,
        "fakes": {},
    }


def default_orchestra_settings() -> dict[str, Any]:
    return {
        "strict_detection": True,
        "keep_debug_file": False,
        "auto_restart_on_discord_fail": True,
        "discord_fails_for_restart": 3,
        "lock_successes": 3,
        "unlock_fails": 3,
        # the old settings were moved into the engine's database once (orchestra.native_migration)
        "native_migrated": False,
        # which programs the orchestrator handles: off (all) / only (these) / skip (all but these)
        "programs_mode": "off",
        "programs": [],
        # a heavy transfer to a server that needs no bypass goes past the engine (WN_DIRECT, owner 2026-12-25)
        "heavy_direct": True,
    }


def default_orchestra_locked_maps() -> dict[str, dict[str, int]]:
    return {askey: {} for askey in ORCHESTRA_ASKEYS}


def default_orchestra_user_locked_maps() -> dict[str, list[str]]:
    return {askey: [] for askey in ORCHESTRA_ASKEYS}


def default_orchestra_user_blocked_maps() -> dict[str, dict[str, list[int]]]:
    return {askey: {} for askey in ORCHESTRA_ASKEYS}


def default_orchestra() -> dict[str, Any]:
    return {
        "settings": default_orchestra_settings(),
        "whitelist": {"user_domains": []},
        "locked": default_orchestra_locked_maps(),
        "user_locked": default_orchestra_user_locked_maps(),
        "user_blocked": default_orchestra_user_blocked_maps(),
        "history": {},
    }


def default_updater() -> dict[str, Any]:
    return {
        # Время последней автопроверки при запуске, которая не нашла
        # обновлений. От него отсчитывается короткая пауза против частых
        # перезапусков подряд.
        "auto_check": {"last_success_at": 0.0},
        # Отметки времени попыток восстановления поставки. Ограничивают
        # переустановку в петле, когда файлы удаляет антивирус.
        "self_repair": {"attempts": []},
        # Версия, о которой пользователь попросил не напоминать при запуске.
        "skipped_version": "",
        # Сколько раз программа сама бралась ставить эту версию. Ограничивает
        # петлю «закрылась — не обновилась — закрылась снова»: после лимита
        # обновление снова предлагается окном, как при ручной проверке.
        "auto_install": {
            "version": "",
            "attempts": 0,
            "from_version": "",
            "granted_at": 0.0,
            "outcome": "",
            # Короткая причина неудачи для сервера очереди: net, hash, exit5…
            "why": "",
            # При «lock» — кто держал файл программы (msmpeng, explorer…).
            "who": "",
            # Каким путём шла установка (files — по файлам, setup — установщиком)
            # и сколько скачано, КиБ: новая версия сообщит это серверу.
            "via": "",
            "dl_kib": 0,
        },
        # «Что нового»: для какой версии окно уже показано, и текст изменений,
        # сохранённый перед установкой, — новая версия покажет его без сети.
        "whats_new": {
            "seen_version": "",
            "pending": {"version": "", "history": []},
        },
    }


def default_blockcheck() -> dict[str, Any]:
    return {
        "user_domains": [],
        # Итоги прошлых подборов стратегии: {"<режим>|<цель>": {"confirmed": [...], "failed": {id: время}}}.
        "strategy_history": {},
        # Итоги прошлых проверок сети, от старых к новым (см. diagnostics.history).
        "check_history": [],
        # Прошлые проверки вкладок «Проверка домена» и «DNS подмена» — в том же виде, что check_history.
        "domain_history": [],
        "dns_history": [],
        "servers_history": [],
        "video_fix_journal": [],
    }


def default_folders() -> dict[str, Any]:
    from folders.defaults import build_default_preset_folders, build_default_profile_folders

    return {
        "version": 1,
        "presets": {
            "winws2": build_default_preset_folders("winws2"),
            "winws1": build_default_preset_folders("winws1"),
        },
        "profiles": build_default_profile_folders(),
    }


def default_profile_identity() -> dict[str, Any]:
    return {
        "winws2": {},
        "winws1": {},
    }


def default_probe_gate() -> dict[str, Any]:
    # Шлюз проб (utils.probe_gate): когда была прошлая плановая проверка каждого вида,
    # {"<вид>": время UNIX}. Перезапуск программы по нему не повторяет проверку.
    return {"last_run": {}}


def default_remote_presets() -> dict[str, Any]:
    return {
        "winws2": {},
        "winws1": {},
    }


def build_default_settings() -> dict[str, Any]:
    return {
        "version": SETTINGS_VERSION,
        "program": default_program(),
        "window": default_window(),
        "appearance": default_appearance(),
        "warnings": default_warnings(),
        "telegram_proxy": default_telegram_proxy(),
        "dns": default_dns(),
        "hosts": default_hosts(),
        "ui_state": default_ui_state(),
        "profile_strategy_state": default_profile_strategy_state(),
        "user_profiles": default_user_profiles(),
        "user_fakes": default_user_fakes(),
        "orchestra": default_orchestra(),
        "updater": default_updater(),
        "blockcheck": default_blockcheck(),
        "folders": default_folders(),
        "profile_identity": default_profile_identity(),
        "remote_presets": default_remote_presets(),
        "probe_gate": default_probe_gate(),
    }
