from __future__ import annotations

import re
from ipaddress import IPv4Address, ip_address
from typing import Any

from settings import schema
from settings.mode import (
    SELECTED_SOURCE_PRESET_FILE_NAME_KEY_WINWS1,
    SELECTED_SOURCE_PRESET_FILE_NAME_KEY_WINWS2,
)
from utils.hidden_errors import hidden_error


def as_dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def as_bool(value: object, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in {"1", "true", "yes", "on"}:
            return True
        if text in {"0", "false", "no", "off"}:
            return False
    return bool(default)


def as_int(value: object, default: int, *, minimum: int | None = None, maximum: int | None = None) -> int:
    try:
        result = int(value)  # type: ignore[arg-type]
    except Exception:
        hidden_error()
        result = int(default)
    if minimum is not None:
        result = max(minimum, result)
    if maximum is not None:
        result = min(maximum, result)
    return result


def as_nullable_int(value: object) -> int | None:
    if value is None:
        return None
    try:
        return int(value)  # type: ignore[arg-type]
    except Exception:
        hidden_error()
        return None


def as_str(value: object, default: str = "") -> str:
    if value is None:
        return str(default or "")
    return str(value)


def as_clean_str(value: object, default: str = "") -> str:
    return as_str(value, default).strip()


def as_nullable_str(value: object) -> str | None:
    text = as_clean_str(value)
    return text or None


def as_str_in(value: object, allowed: frozenset[str], default: str) -> str:
    text = as_clean_str(value).lower()
    if text in allowed:
        return text
    return default


def normalize_hex_secret(value: object) -> str:
    text = as_clean_str(value).lower()
    if len(text) != 32:
        return ""
    if not all(ch in "0123456789abcdef" for ch in text):
        return ""
    return text


def normalize_domain(value: object) -> str:
    text = as_clean_str(value).strip(".").lower()
    if not text or len(text) > 253:
        return ""
    labels = text.split(".")
    if any(not label or len(label) > 63 for label in labels):
        return ""
    allowed = set("abcdefghijklmnopqrstuvwxyz0123456789-")
    for label in labels:
        if label.startswith("-") or label.endswith("-"):
            return ""
        if any(ch not in allowed for ch in label):
            return ""
    return text


def unique_str_list(value: object) -> list[str]:
    if not isinstance(value, (list, tuple, set)):
        return []
    result: list[str] = []
    seen: set[str] = set()
    for item in value:
        text = as_clean_str(item)
        if not text:
            continue
        normalized = text.lower()
        if normalized in seen:
            continue
        seen.add(normalized)
        result.append(text)
    return result


def _is_valid_domain(value: str) -> bool:
    if not value or len(value) > 253:
        return False
    if value.startswith(".") or value.endswith("."):
        return False
    labels = value.split(".")
    if len(labels) < 2:
        return False
    for label in labels:
        if not label or len(label) > 63:
            return False
        if label[0] == "-" or label[-1] == "-":
            return False
        if not all(ch.isalnum() or ch == "-" for ch in label):
            return False
    return len(labels[-1]) >= 2 and any(ch.isalpha() for ch in labels[-1])


def unique_domain_list(value: object) -> list[str]:
    if isinstance(value, str):
        raw_items = value.replace(",", " ").replace(";", " ").split()
    elif isinstance(value, (list, tuple, set)):
        raw_items = []
        for item in value:
            if isinstance(item, str):
                raw_items.extend(item.replace(",", " ").replace(";", " ").split())
    else:
        raw_items = []
    result: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        domain = item.strip().lower()
        if domain in seen or not _is_valid_domain(domain):
            continue
        seen.add(domain)
        result.append(domain)
    return result


def unique_dc_ip_list(value: object) -> list[str]:
    if isinstance(value, str):
        raw_items = value.replace(",", " ").replace(";", " ").split()
    elif isinstance(value, (list, tuple, set)):
        raw_items = []
        for item in value:
            if isinstance(item, str):
                raw_items.extend(item.replace(",", " ").replace(";", " ").split())
    else:
        raw_items = []

    by_dc: dict[int, str] = {}
    order: list[int] = []
    for item in raw_items:
        text = item.strip()
        if ":" not in text:
            continue
        dc_text, ip_text = text.split(":", 1)
        try:
            dc = int(dc_text.strip())
            ip = str(IPv4Address(ip_text.strip()))
        except Exception:
            hidden_error()
            continue
        if dc not in {1, 2, 3, 4, 5, 203}:
            continue
        if dc not in by_dc:
            order.append(dc)
        by_dc[dc] = ip
    return [f"{dc}:{by_dc[dc]}" for dc in order]


def unique_int_list(value: object) -> list[int]:
    if not isinstance(value, (list, tuple, set)):
        return []
    result: list[int] = []
    seen: set[int] = set()
    for item in value:
        try:
            number = int(item)  # type: ignore[arg-type]
        except Exception:
            hidden_error()
            continue
        if number in seen:
            continue
        seen.add(number)
        result.append(number)
    return result


def unique_ip_list(value: object) -> list[str]:
    if isinstance(value, str):
        raw_items = value.replace(",", " ").replace(";", " ").split()
    elif isinstance(value, (list, tuple, set)):
        raw_items = []
        for item in value:
            if isinstance(item, str):
                raw_items.extend(item.replace(",", " ").replace(";", " ").split())
            else:
                raw_items.append(str(item))
    else:
        raw_items = []

    result: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        try:
            normalized = str(ip_address(str(item).strip()))
        except Exception:
            hidden_error()
            continue
        if normalized in seen:
            continue
        seen.add(normalized)
        result.append(normalized)
    return result


def normalize_custom_dns_servers(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    result: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_names: set[str] = set()
    for index, item in enumerate(value):
        raw = as_dict(item)
        server_id = as_clean_str(raw.get("id")) or f"custom-{index + 1}"
        name = as_clean_str(raw.get("name")) or "Свой DNS"
        ipv4 = [ip for ip in unique_ip_list(raw.get("ipv4")) if "." in ip]
        ipv6 = [ip for ip in unique_ip_list(raw.get("ipv6")) if ":" in ip]
        if not ipv4 and not ipv6:
            continue
        # Адрес шифрованного DNS (DoH): только https и без пробелов, иначе его нет.
        doh = as_clean_str(raw.get("doh"))
        if not doh.lower().startswith("https://") or any(char.isspace() for char in doh):
            doh = ""
        server_id_key = server_id.lower()
        name_key = name.lower()
        if server_id_key in seen_ids or name_key in seen_names:
            continue
        seen_ids.add(server_id_key)
        seen_names.add(name_key)
        result.append({
            "id": server_id,
            "name": name,
            "ipv4": ipv4,
            "ipv6": ipv6,
            "doh": doh,
        })
    return result


def normalize_lookup_key(value: object) -> str:
    return as_clean_str(value).lower()


def normalize_askey(value: object) -> str:
    normalized = as_clean_str(value).lower()
    return normalized if normalized in schema.ORCHESTRA_ASKEYS else "tls"


def normalize_program(data: object) -> dict[str, Any]:
    raw = as_dict(data)
    defaults = schema.default_program()
    return {
        "dpi_autostart": as_bool(raw.get("dpi_autostart"), defaults["dpi_autostart"]),
        "gui_autostart_enabled": as_bool(raw.get("gui_autostart_enabled"), defaults["gui_autostart_enabled"]),
        "strategy_launch_method": as_str_in(raw.get("strategy_launch_method"), schema.VALID_LAUNCH_METHODS, defaults["strategy_launch_method"]),
        SELECTED_SOURCE_PRESET_FILE_NAME_KEY_WINWS1: as_clean_str(
            raw.get(SELECTED_SOURCE_PRESET_FILE_NAME_KEY_WINWS1),
            defaults[SELECTED_SOURCE_PRESET_FILE_NAME_KEY_WINWS1],
        ),
        SELECTED_SOURCE_PRESET_FILE_NAME_KEY_WINWS2: as_clean_str(
            raw.get(SELECTED_SOURCE_PRESET_FILE_NAME_KEY_WINWS2),
            defaults[SELECTED_SOURCE_PRESET_FILE_NAME_KEY_WINWS2],
        ),
        "auto_update_enabled": as_bool(raw.get("auto_update_enabled"), defaults["auto_update_enabled"]),
        "reports_enabled": as_bool(raw.get("reports_enabled"), defaults["reports_enabled"]),
        "share_updates_lan": as_bool(raw.get("share_updates_lan"), defaults["share_updates_lan"]),
        "share_updates_internet": as_bool(raw.get("share_updates_internet"), defaults["share_updates_internet"]),
        "discord_auto_restart": as_bool(raw.get("discord_auto_restart"), defaults["discord_auto_restart"]),
        "max_blocked": as_bool(raw.get("max_blocked"), defaults["max_blocked"]),
        "russian_state_media_blocked": as_bool(
            raw.get("russian_state_media_blocked"),
            defaults["russian_state_media_blocked"],
        ),
        "defender_disabled": as_bool(raw.get("defender_disabled"), defaults["defender_disabled"]),
        "last_seen_version": as_clean_str(
            raw.get("last_seen_version"),
            defaults["last_seen_version"],
        ),
    }


def normalize_window(data: object) -> dict[str, Any]:
    raw = as_dict(data)
    defaults = schema.default_window()
    return {
        "x": as_nullable_int(raw.get("x")),
        "y": as_nullable_int(raw.get("y")),
        "width": as_nullable_int(raw.get("width")),
        "height": as_nullable_int(raw.get("height")),
        "maximized": as_bool(raw.get("maximized"), defaults["maximized"]),
        "opacity": as_int(raw.get("opacity"), defaults["opacity"], minimum=0, maximum=100),
        "tray_close_mode": as_str_in(
            raw.get("tray_close_mode"),
            schema.VALID_TRAY_CLOSE_MODES,
            defaults["tray_close_mode"],
        ),
    }


def normalize_appearance(data: object) -> dict[str, Any]:
    raw = as_dict(data)
    defaults = schema.default_appearance()
    return {
        "display_mode": as_str_in(raw.get("display_mode"), schema.VALID_DISPLAY_MODES, defaults["display_mode"]),
        "ui_language": as_str_in(raw.get("ui_language"), schema.VALID_UI_LANGUAGES, defaults["ui_language"]),
        "accent_color": as_nullable_str(raw.get("accent_color")),
        "follow_windows_accent": as_bool(raw.get("follow_windows_accent"), defaults["follow_windows_accent"]),
        "tinted_background": as_bool(raw.get("tinted_background"), defaults["tinted_background"]),
        "tinted_background_intensity": as_int(
            raw.get("tinted_background_intensity"),
            defaults["tinted_background_intensity"],
            minimum=0,
            maximum=schema.MAX_TINTED_INTENSITY,
        ),
        "background_preset": as_str_in(raw.get("background_preset"), schema.VALID_BACKGROUND_PRESETS, defaults["background_preset"]),
        "rkn_background": as_nullable_str(raw.get("rkn_background")),
        "animations_enabled": as_bool(raw.get("animations_enabled"), defaults["animations_enabled"]),
        "smooth_scroll_enabled": as_bool(raw.get("smooth_scroll_enabled"), defaults["smooth_scroll_enabled"]),
        "editor_smooth_scroll_enabled": as_bool(raw.get("editor_smooth_scroll_enabled"), defaults["editor_smooth_scroll_enabled"]),
        "live_animations_enabled": as_bool(raw.get("live_animations_enabled"), defaults["live_animations_enabled"]),
        "sidebar_icon_style": as_str_in(
            raw.get("sidebar_icon_style"),
            schema.VALID_SIDEBAR_ICON_STYLES,
            defaults["sidebar_icon_style"],
        ),
        "garland_enabled": as_bool(raw.get("garland_enabled"), defaults["garland_enabled"]),
        "snowflakes_enabled": as_bool(raw.get("snowflakes_enabled"), defaults["snowflakes_enabled"]),
        "hidden_premium_look": as_clean_str(raw.get("hidden_premium_look"), defaults["hidden_premium_look"])[:40],
        "selected_theme": as_clean_str(raw.get("selected_theme"), defaults["selected_theme"]),
    }


def normalize_warnings(data: object) -> dict[str, Any]:
    raw = as_dict(data)
    defaults = schema.default_warnings()
    return {
        "tray_hint_shown": as_bool(raw.get("tray_hint_shown"), defaults["tray_hint_shown"]),
        "disable_telega_warning": as_bool(raw.get("disable_telega_warning"), defaults["disable_telega_warning"]),
        "disable_kaspersky_warning": as_bool(raw.get("disable_kaspersky_warning"), defaults["disable_kaspersky_warning"]),
        "isp_dns_info_shown": as_bool(raw.get("isp_dns_info_shown"), defaults["isp_dns_info_shown"]),
        "tg_proxy_deeplink_done": as_bool(raw.get("tg_proxy_deeplink_done"), defaults["tg_proxy_deeplink_done"]),
        "onboarding_tour_done": as_bool(raw.get("onboarding_tour_done"), defaults["onboarding_tour_done"]),
        "profile_display_order_hint_shown": as_bool(
            raw.get("profile_display_order_hint_shown"),
            defaults["profile_display_order_hint_shown"],
        ),
    }


def normalize_telegram_proxy(data: object) -> dict[str, Any]:
    raw = as_dict(data)
    defaults = schema.default_telegram_proxy()
    mode = as_str_in(raw.get("mode"), schema.VALID_TG_PROXY_MODES, defaults["mode"])
    host = as_clean_str(raw.get("host"), defaults["host"]) or defaults["host"]
    # Единый переход со старого значения по умолчанию 127.0.0.1 на 0.0.0.0 («вся сеть»).
    # Флаг ставится при первом чтении, так что последующий выбор 127.0.0.1 сохраняется.
    if not as_bool(raw.get("lan_default_applied"), False) and host == "127.0.0.1":
        host = defaults["host"]
    return {
        "enabled": as_bool(raw.get("enabled"), defaults["enabled"]),
        "host": host,
        "lan_default_applied": True,
        "port": as_int(raw.get("port"), defaults["port"], minimum=1024, maximum=65535),
        "mode": mode,
        "upstream_enabled": as_bool(raw.get("upstream_enabled"), defaults["upstream_enabled"]),
        "upstream_host": as_clean_str(raw.get("upstream_host"), defaults["upstream_host"]),
        "upstream_port": as_int(
            raw.get("upstream_port"),
            defaults["upstream_port"],
            minimum=1,
            maximum=65535,
        ),
        "upstream_preset_id": as_clean_str(raw.get("upstream_preset_id"), defaults["upstream_preset_id"]),
        "upstream_mode": as_str_in(
            raw.get("upstream_mode"),
            schema.VALID_TG_PROXY_UPSTREAM_MODES,
            defaults["upstream_mode"],
        ),
        "upstream_udp_enabled": as_bool(
            raw.get("upstream_udp_enabled"),
            defaults["upstream_udp_enabled"],
        ),
        "upstream_user": as_clean_str(raw.get("upstream_user"), defaults["upstream_user"]),
        "upstream_pass": as_str(raw.get("upstream_pass"), defaults["upstream_pass"]),
        "cloudflare_enabled": as_bool(raw.get("cloudflare_enabled"), defaults["cloudflare_enabled"]),
        "cloudflare_domains": unique_domain_list(raw.get("cloudflare_domains")),
        "cloudflare_worker_enabled": as_bool(
            raw.get("cloudflare_worker_enabled"),
            defaults["cloudflare_worker_enabled"],
        ),
        "cloudflare_worker_domains": unique_domain_list(raw.get("cloudflare_worker_domains")),
        "mtproxy_secret": normalize_hex_secret(raw.get("mtproxy_secret")),
        "dc_ip": unique_dc_ip_list(raw.get("dc_ip")),
        "pool_size": as_int(raw.get("pool_size"), defaults["pool_size"], minimum=0, maximum=32),
        "buffer_kb": as_int(raw.get("buffer_kb"), defaults["buffer_kb"], minimum=4, maximum=4096),
        "fake_tls_domain": normalize_domain(raw.get("fake_tls_domain")),
        "proxy_protocol": as_bool(raw.get("proxy_protocol"), defaults["proxy_protocol"]),
        "auto_deeplink": as_bool(raw.get("auto_deeplink"), defaults["auto_deeplink"]),
    }


def normalize_dns(data: object) -> dict[str, Any]:
    raw = as_dict(data)
    return {
        "custom_servers": normalize_custom_dns_servers(raw.get("custom_servers")),
        "doh_enabled": as_bool(raw.get("doh_enabled"), True),
        "zapret_dns_server": _normalize_zapret_dns_server(raw.get("zapret_dns_server")),
        "learned_servers": _normalize_learned_servers(raw.get("learned_servers")),
        "spare_enabled": as_bool(raw.get("spare_enabled"), True),
        "spare": _normalize_dns_spare(raw.get("spare")),
        "engine_upgrade": as_clean_str(raw.get("engine_upgrade")),
        "engine_lost": unique_str_list(raw.get("engine_lost"))[:32],
    }


def _unix_time(value: object) -> float:
    try:
        return max(float(value or 0.0), 0.0)
    except (TypeError, ValueError):
        return 0.0


def _normalize_dns_spare(data: object) -> dict[str, Any]:
    raw = as_dict(data)
    adapters = raw.get("adapters")
    return {
        "server": as_clean_str(raw.get("server")),
        "adapters": [str(item).strip() for item in adapters if str(item or "").strip()][:32] if isinstance(adapters, list) else [],
        "since": _unix_time(raw.get("since")),
        "returned_at": _unix_time(raw.get("returned_at")),
    }


def _global_ipv4_list(value: object, limit: int) -> list[str]:
    result: list[str] = []
    for item in value if isinstance(value, list) else []:
        try:
            address = ip_address(str(item).strip())
        except ValueError:
            continue
        if address.version == 4 and address.is_global and address.compressed not in result:
            result.append(address.compressed)
    return result[:limit]


def _normalize_zapret_dns_server(data: object) -> dict[str, Any]:
    """Узнанный адрес Zapret DNS: только глобальные IPv4, время — неотрицательное число."""
    raw = as_dict(data)
    try:
        checked_at = max(float(raw.get("checked_at") or 0.0), 0.0)
    except (TypeError, ValueError):
        checked_at = 0.0
    return {
        "ipv4": _global_ipv4_list(raw.get("ipv4"), 2),
        "former_ipv4": _global_ipv4_list(raw.get("former_ipv4"), 8),
        "checked_at": checked_at,
        "relay_ipv4": _global_ipv4_list(raw.get("relay_ipv4"), 2),
    }


MAX_LEARNED_SERVERS = 64


def _normalize_learned_servers(data: object) -> dict[str, Any]:
    """Узнанные адреса чужих серверов: только глобальные IPv4, имя — непустая строка, число серверов ограничено."""
    result: dict[str, Any] = {}
    for raw_name, raw_value in as_dict(data).items():
        name = as_clean_str(raw_name)
        if not name or len(result) >= MAX_LEARNED_SERVERS:
            continue
        raw = as_dict(raw_value)
        try:
            checked_at = max(float(raw.get("checked_at") or 0.0), 0.0)
        except (TypeError, ValueError):
            checked_at = 0.0
        ipv4 = _global_ipv4_list(raw.get("ipv4"), 4)
        if not ipv4:
            continue
        result[name] = {"ipv4": ipv4, "former_ipv4": _global_ipv4_list(raw.get("former_ipv4"), 8), "checked_at": checked_at}
    return result


def normalize_hosts(data: object) -> dict[str, Any]:
    raw = as_dict(data)
    selection_raw = as_dict(raw.get("selection"))
    selection: dict[str, str] = {}
    for raw_service_name, raw_profile_name in selection_raw.items():
        service_name = as_clean_str(raw_service_name)
        profile_name = as_clean_str(raw_profile_name)
        if service_name and profile_name:
            selection[service_name] = profile_name
    return {
        "active_domains": unique_str_list(raw.get("active_domains")),
        "selection": selection,
        "engine": _normalize_hosts_engine(raw.get("engine")),
        "health": {str(name): dict(item) for name, item in as_dict(raw.get("health")).items() if isinstance(item, dict)},
    }


def _normalize_hosts_engine(data: object) -> dict[str, Any]:
    """Набор проверенных адресов hosts: только строки и пары «имя, адрес». Смысл проверяет hosts.catalog_overlay."""
    raw = as_dict(data)
    services: dict[str, dict[str, list[list[str]]]] = {}
    for service_id, profiles in as_dict(raw.get("services")).items():
        kept: dict[str, list[list[str]]] = {}
        for profile_id, rows in as_dict(profiles).items():
            pairs = [
                [as_clean_str(row[0]), as_clean_str(row[1])]
                for row in (rows if isinstance(rows, list) else [])
                if isinstance(row, (list, tuple)) and len(row) == 2 and as_clean_str(row[0]) and as_clean_str(row[1])
            ]
            if pairs and as_clean_str(profile_id):
                kept[as_clean_str(profile_id)] = pairs
        if kept and as_clean_str(service_id):
            services[as_clean_str(service_id)] = kept
    pool: dict[str, dict[str, list[str]]] = {}
    for service_id, hosts in as_dict(raw.get("pool")).items():
        found = {
            as_clean_str(host): unique_str_list(addresses)
            for host, addresses in as_dict(hosts).items()
            if as_clean_str(host) and unique_str_list(addresses)
        }
        if found and as_clean_str(service_id):
            pool[as_clean_str(service_id)] = found
    return {
        "catalog": as_clean_str(raw.get("catalog")),
        "checked_at": as_clean_str(raw.get("checked_at")),
        "suspects": unique_str_list(raw.get("suspects")),
        "services": services,
        "pool": pool,
    }


def normalize_ui_state(data: object) -> dict[str, Any]:
    raw = as_dict(data)
    defaults = schema.default_ui_state()
    return {
        "sidebar_expanded": as_bool(raw.get("sidebar_expanded"), defaults["sidebar_expanded"]),
    }


_STRATEGY_GROUP_KEY = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
# Группировка списка готовых стратегий (profile.strategy_list). Обычная,
# по способу обхода, не записывается.
_STRATEGY_LIST_GROUPINGS = frozenset({"series", "source"})


def normalize_profile_strategy_state(data: object) -> dict[str, Any]:
    raw = as_dict(data)

    profiles: dict[str, Any] = {}
    raw_profiles = as_dict(raw.get("profiles"))
    for raw_profile_key, raw_profile_row in raw_profiles.items():
        profile_key = as_clean_str(raw_profile_key)
        if not (
            profile_key.startswith("uid:")
            or profile_key.startswith("name:")
            or profile_key.startswith("sig:")
        ):
            continue
        profile_row = as_dict(raw_profile_row)
        raw_strategies = as_dict(profile_row.get("strategies"))
        strategies: dict[str, Any] = {}
        for raw_strategy_id, raw_strategy_row in raw_strategies.items():
            strategy_id = as_clean_str(raw_strategy_id)
            if not strategy_id or strategy_id in {"none", "custom"}:
                continue
            strategy_row = as_dict(raw_strategy_row)
            rating = as_clean_str(strategy_row.get("rating")).lower()
            if rating not in {"", "work", "notwork"}:
                rating = ""
            favorite = as_bool(strategy_row.get("favorite"), False)
            if not rating and not favorite:
                continue
            normalized_row: dict[str, Any] = {
                "favorite": favorite,
                "rating": rating,
            }
            updated_at = as_clean_str(strategy_row.get("updated_at"))
            if updated_at:
                normalized_row["updated_at"] = updated_at
            strategies[strategy_id] = normalized_row
        normalized_profile_row: dict[str, Any] = {}
        if strategies:
            normalized_profile_row["strategies"] = strategies
        # Группа стратегий, оставленная открытой у профиля: ключ группы или ""
        # (все группы свёрнуты).
        raw_open_group = profile_row.get("open_group")
        if isinstance(raw_open_group, str):
            open_group = raw_open_group.strip()
            if not open_group or _STRATEGY_GROUP_KEY.match(open_group):
                normalized_profile_row["open_group"] = open_group
        if normalized_profile_row:
            profiles[profile_key] = normalized_profile_row

    normalized: dict[str, Any] = {
        "version": 1,
        "profiles": profiles,
    }
    grouping = as_clean_str(raw.get("grouping")).lower()
    if grouping in _STRATEGY_LIST_GROUPINGS:
        normalized["grouping"] = grouping
    return normalized


def normalize_user_profiles(data: object) -> dict[str, Any]:
    raw = as_dict(data)
    profiles: dict[str, Any] = {}
    for raw_profile_id, raw_profile in as_dict(raw.get("profiles")).items():
        profile_id = normalize_lookup_key(raw_profile_id)
        profile = as_dict(raw_profile)
        name = as_clean_str(profile.get("name"))
        protocol = as_clean_str(profile.get("protocol")).lower()
        ports = as_clean_str(profile.get("ports"))
        hostlist = as_clean_str(profile.get("hostlist"))
        ipset = as_clean_str(profile.get("ipset"))
        if not profile_id or not name or protocol not in {"tcp", "udp", "l7"} or not ports or not hostlist or not ipset:
            continue
        profiles[profile_id] = {
            "name": name,
            "protocol": protocol,
            "ports": ports,
            "hostlist": hostlist,
            "ipset": ipset,
        }
    return {
        "version": 1,
        "profiles": profiles,
    }


def normalize_user_fakes(data: object) -> dict[str, Any]:
    """Свои фейки: строка без обязательных полей или с чужим форматом отбрасывается.

    Правила имени и файла — те же, что проверяет ``fakes.user_fakes`` при
    добавлении, поэтому здесь отсекается только испорченная запись.
    """
    from fakes.user_fakes import normalize_user_fake_row

    raw = as_dict(data)
    fakes: dict[str, Any] = {}
    for raw_name, raw_row in as_dict(raw.get("fakes")).items():
        name = str(raw_name or "").strip()
        row = normalize_user_fake_row(name, raw_row)
        if row is not None:
            fakes[name] = row
    return {
        "version": 1,
        "fakes": fakes,
    }


def normalize_orchestra_settings(data: object) -> dict[str, Any]:
    raw = as_dict(data)
    defaults = schema.default_orchestra_settings()
    return {
        "strict_detection": as_bool(raw.get("strict_detection"), defaults["strict_detection"]),
        "keep_debug_file": as_bool(raw.get("keep_debug_file"), defaults["keep_debug_file"]),
        "auto_restart_on_discord_fail": as_bool(
            raw.get("auto_restart_on_discord_fail"),
            defaults["auto_restart_on_discord_fail"],
        ),
        "discord_fails_for_restart": as_int(
            raw.get("discord_fails_for_restart"),
            defaults["discord_fails_for_restart"],
            minimum=1,
        ),
        "lock_successes": as_int(raw.get("lock_successes"), defaults["lock_successes"], minimum=1),
        "unlock_fails": as_int(raw.get("unlock_fails"), defaults["unlock_fails"], minimum=1),
        # kept, not dropped: without it the old locks came back after «Сбросить обучение» emptied the database
        "native_migrated": as_bool(raw.get("native_migrated"), defaults["native_migrated"]),
        "programs_mode": str(raw.get("programs_mode")) if raw.get("programs_mode") in ("off", "only", "skip") else defaults["programs_mode"],
        "programs": unique_str_list(raw.get("programs")),
        "heavy_direct": as_bool(raw.get("heavy_direct"), defaults["heavy_direct"]),
    }


def normalize_orchestra_locked_maps(data: object) -> dict[str, dict[str, int]]:
    raw = as_dict(data)
    normalized: dict[str, dict[str, int]] = {}
    for askey in schema.ORCHESTRA_ASKEYS:
        source = as_dict(raw.get(askey))
        entries: dict[str, int] = {}
        for lookup_key, strategy in source.items():
            target = normalize_lookup_key(lookup_key)
            if not target:
                continue
            entries[target] = as_int(strategy, 0, minimum=0)
        normalized[askey] = entries
    return normalized


def normalize_orchestra_user_locked_maps(data: object) -> dict[str, list[str]]:
    raw = as_dict(data)
    normalized: dict[str, list[str]] = {}
    for askey in schema.ORCHESTRA_ASKEYS:
        values = unique_str_list(raw.get(askey))
        normalized[askey] = [normalize_lookup_key(item) for item in values if normalize_lookup_key(item)]
    return normalized


def normalize_orchestra_user_blocked_maps(data: object) -> dict[str, dict[str, list[int]]]:
    raw = as_dict(data)
    normalized: dict[str, dict[str, list[int]]] = {}
    for askey in schema.ORCHESTRA_ASKEYS:
        source = as_dict(raw.get(askey))
        entries: dict[str, list[int]] = {}
        for lookup_key, strategies in source.items():
            target = normalize_lookup_key(lookup_key)
            if not target:
                continue
            entries[target] = unique_int_list(strategies)
        normalized[askey] = entries
    return normalized


def normalize_orchestra_history(data: object) -> dict[str, Any]:
    raw = as_dict(data)
    normalized: dict[str, dict[str, dict[str, int]]] = {}
    for lookup_key, strategies in raw.items():
        target = normalize_lookup_key(lookup_key)
        if not target:
            continue
        strategies_raw = as_dict(strategies)
        strategies_out: dict[str, dict[str, int]] = {}
        for strategy_key, metrics in strategies_raw.items():
            strategy_name = as_clean_str(strategy_key)
            if not strategy_name:
                continue
            metrics_raw = as_dict(metrics)
            strategies_out[strategy_name] = {
                "successes": as_int(metrics_raw.get("successes"), 0, minimum=0),
                "failures": as_int(metrics_raw.get("failures"), 0, minimum=0),
            }
        normalized[target] = strategies_out
    return normalized


def normalize_orchestra(data: object) -> dict[str, Any]:
    raw = as_dict(data)
    whitelist_raw = as_dict(raw.get("whitelist"))
    return {
        "settings": normalize_orchestra_settings(raw.get("settings")),
        "whitelist": {
            "user_domains": [
                normalize_lookup_key(item)
                for item in unique_str_list(whitelist_raw.get("user_domains"))
                if normalize_lookup_key(item)
            ],
        },
        "locked": normalize_orchestra_locked_maps(raw.get("locked")),
        "user_locked": normalize_orchestra_user_locked_maps(raw.get("user_locked")),
        "user_blocked": normalize_orchestra_user_blocked_maps(raw.get("user_blocked")),
        "history": normalize_orchestra_history(raw.get("history")),
    }


SELF_REPAIR_ATTEMPTS_KEPT = 20


def normalize_self_repair(data: object) -> dict[str, Any]:
    raw = as_dict(data)
    attempts: list[int] = []
    raw_attempts = raw.get("attempts")
    # Испорченное значение (число, строка) — не список попыток: читаем как пустой,
    # иначе TypeError ронял бы каждое чтение настроек.
    for item in raw_attempts if isinstance(raw_attempts, (list, tuple)) else ():
        stamp = as_int(item, 0, minimum=0)
        if stamp:
            attempts.append(stamp)
    attempts.sort()
    return {"attempts": attempts[-SELF_REPAIR_ATTEMPTS_KEPT:]}


# started — программа взялась ставить версию; failed — установщик не справился
# (это держит раздачу версии); missed — версия не скачалась или не дошла до
# установщика (раздачу не держит, сервер только считает причины).
AUTO_INSTALL_OUTCOMES = ("", "started", "failed", "missed")
AUTO_INSTALL_WHY_RE = re.compile(r"\A[a-z][a-z0-9]{0,15}\Z")
AUTO_INSTALL_VIA = ("", "files", "setup")


def normalize_auto_install(data: object) -> dict[str, Any]:
    raw = as_dict(data)
    version = as_clean_str(raw.get("version"), "")
    try:
        granted_at = max(float(raw.get("granted_at") or 0.0), 0.0)
    except (TypeError, ValueError):
        granted_at = 0.0
    outcome = as_clean_str(raw.get("outcome"), "")
    if not (version and outcome in AUTO_INSTALL_OUTCOMES):
        outcome = ""
    why = as_clean_str(raw.get("why"), "")
    who = as_clean_str(raw.get("who"), "")
    via = as_clean_str(raw.get("via"), "")
    return {
        "version": version,
        "attempts": as_int(raw.get("attempts"), 0, minimum=0) if version else 0,
        # С какой версии и когда программа взялась обновляться сама и чем это
        # кончилось: новая версия сообщает об этом серверу один раз.
        "from_version": as_clean_str(raw.get("from_version"), "") if version else "",
        "granted_at": granted_at if version else 0.0,
        "outcome": outcome,
        "why": why if outcome in ("failed", "missed") and AUTO_INSTALL_WHY_RE.fullmatch(why) else "",
        "who": who if outcome == "failed" and AUTO_INSTALL_WHY_RE.fullmatch(who) else "",
        "via": via if version and via in AUTO_INSTALL_VIA else "",
        "dl_kib": as_int(raw.get("dl_kib"), 0, minimum=0) if version else 0,
    }


def normalize_updater(data: object) -> dict[str, Any]:
    raw = as_dict(data)
    auto_check_raw = as_dict(raw.get("auto_check"))
    try:
        last_success_at = max(float(auto_check_raw.get("last_success_at") or 0.0), 0.0)
    except (TypeError, ValueError):
        last_success_at = 0.0

    return {
        "auto_check": {"last_success_at": last_success_at},
        "self_repair": normalize_self_repair(raw.get("self_repair")),
        "skipped_version": as_clean_str(raw.get("skipped_version"), ""),
        "auto_install": normalize_auto_install(raw.get("auto_install")),
        "whats_new": normalize_whats_new(raw.get("whats_new")),
    }


WHATS_NEW_HISTORY_KEPT = 40
WHATS_NEW_NOTES_MAX_CHARS = 20000


def normalize_whats_new(data: object) -> dict[str, Any]:
    raw = as_dict(data)
    pending_raw = as_dict(raw.get("pending"))
    history: list[dict[str, str]] = []
    raw_history = pending_raw.get("history")
    for item in raw_history if isinstance(raw_history, list) else ():
        entry = as_dict(item)
        version = as_clean_str(entry.get("version"), "")
        if not version:
            continue
        history.append(
            {
                "version": version,
                "notes": str(entry.get("notes") or "")[:WHATS_NEW_NOTES_MAX_CHARS],
                "published_at": as_clean_str(entry.get("published_at"), ""),
                "url": as_clean_str(entry.get("url"), ""),
                # Сохранённое до этого флага считалось целиком новым.
                "is_new": bool(entry.get("is_new", True)),
            }
        )
    return {
        "seen_version": as_clean_str(raw.get("seen_version"), ""),
        "pending": {
            "version": as_clean_str(pending_raw.get("version"), ""),
            "history": history[:WHATS_NEW_HISTORY_KEPT],
        },
    }


def normalize_blockcheck_strategy_history(data: object) -> dict[str, Any]:
    history: dict[str, dict[str, Any]] = {}
    for raw_key, raw_value in as_dict(data).items():
        key = as_clean_str(raw_key).lower()
        if not key:
            continue
        entry = as_dict(raw_value)
        confirmed = [item for item in unique_str_list(entry.get("confirmed")) if item]
        failed: dict[str, float] = {}
        for raw_id, raw_time in as_dict(entry.get("failed")).items():
            strategy_id = as_clean_str(raw_id)
            if not strategy_id:
                continue
            try:
                failed[strategy_id] = max(float(raw_time), 0.0)
            except (TypeError, ValueError):
                continue
        history[key] = {"confirmed": confirmed, "failed": failed}
    return history


def _history_text(value: object) -> str:
    return as_clean_str(value)[: schema.CHECK_HISTORY_TEXT_LIMIT]


def normalize_check_history(data: object) -> list[dict[str, Any]]:
    """История проверок сети: только известные поля, ограниченной длины, последние записи."""
    runs: list[dict[str, Any]] = []
    for raw_run in data if isinstance(data, list) else ():
        run = as_dict(raw_run)
        kind = as_clean_str(run.get("kind"))
        time_text = as_clean_str(run.get("time"))
        if not kind or not time_text:
            continue
        states: dict[str, str] = {}
        for raw_name, raw_level in as_dict(run.get("states")).items():
            name = _history_text(raw_name)
            level = as_clean_str(raw_level)
            if name and level in schema.CHECK_HISTORY_LEVELS and len(states) < schema.CHECK_HISTORY_STATES_LIMIT:
                states[name] = level
        problems = [
            text
            for text in (_history_text(item) for item in (run.get("problems") if isinstance(run.get("problems"), list) else ()))
            if text
        ][: schema.CHECK_HISTORY_PROBLEMS_LIMIT]
        runs.append(
            {
                "kind": kind[:40],
                "time": time_text[:40],
                "title": _history_text(run.get("title")),
                "level": as_str_in(run.get("level"), schema.CHECK_HISTORY_LEVELS, "unknown"),
                "headline": _history_text(run.get("headline")),
                "problems": problems,
                "states": states,
                "log_file": as_clean_str(run.get("log_file"))[:520],
                # Условия проверки: работал ли Zapret и с каким пресетом, были ли VPN, как ведёт себя фильтр.
                "zapret": as_str_in(run.get("zapret"), schema.CHECK_HISTORY_ZAPRET, ""),
                "preset": _history_text(run.get("preset")),
                "tools": run.get("tools") is True,
                "habit": as_clean_str(run.get("habit"))[:40],
            }
        )
    return runs[-schema.CHECK_HISTORY_LIMIT :]


def normalize_video_fix_journal(data: object) -> list[dict[str, Any]]:
    """Журнал исправлений видео: только известные действия и итоги, счётчики — неотрицательные целые, последние записи."""

    def _count(value: object) -> int:
        return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 1000 else 0

    entries: list[dict[str, Any]] = []
    for raw in data if isinstance(data, list) else ():
        item = as_dict(raw)
        action = as_clean_str(item.get("action"))
        time_text = as_clean_str(item.get("time"))
        if action not in schema.VIDEO_FIX_ACTIONS or not time_text:
            continue
        before = as_dict(item.get("before"))
        entries.append(
            {
                "action": action,
                "target": _history_text(item.get("target")),
                "time": time_text[:40],
                "network": as_clean_str(item.get("network"))[:120],
                "before": {"answering": _count(before.get("answering")), "total": _count(before.get("total"))},
                "verdict": as_str_in(item.get("verdict"), schema.VIDEO_FIX_VERDICTS, ""),
            }
        )
    return entries[-schema.VIDEO_FIX_JOURNAL_LIMIT :]


def normalize_blockcheck(data: object) -> dict[str, Any]:
    raw = as_dict(data)
    return {
        "user_domains": [
            normalize_lookup_key(item)
            for item in unique_str_list(raw.get("user_domains"))
            if normalize_lookup_key(item)
        ],
        "strategy_history": normalize_blockcheck_strategy_history(raw.get("strategy_history")),
        "check_history": normalize_check_history(raw.get("check_history")),
        "video_fix_journal": normalize_video_fix_journal(raw.get("video_fix_journal")),
        **{
            key: normalize_check_history(raw.get(key))[-schema.TAB_HISTORY_LIMIT :]
            for key in schema.TAB_HISTORY_KEYS
        },
    }


def normalize_folders(data: object) -> dict[str, Any]:
    from folders.defaults import build_default_preset_folders, build_default_profile_folders
    from folders.store import normalize_folder_state

    raw = as_dict(data)
    raw_presets = as_dict(raw.get("presets"))
    return {
        "version": 1,
        "presets": {
            "winws2": normalize_folder_state(raw_presets.get("winws2"), build_default_preset_folders("winws2")),
            "winws1": normalize_folder_state(raw_presets.get("winws1"), build_default_preset_folders("winws1")),
        },
        "profiles": normalize_folder_state(raw.get("profiles"), build_default_profile_folders()),
    }


def normalize_profile_identity(data: object) -> dict[str, Any]:
    from profile.identity import normalize_identity_registry

    raw = as_dict(data)
    return {
        "winws2": normalize_identity_registry(raw.get("winws2")),
        "winws1": normalize_identity_registry(raw.get("winws1")),
    }


def _normalize_remote_preset_binding(data: object) -> dict[str, Any] | None:
    raw = as_dict(data)
    url = str(raw.get("url") or "").strip()
    if not url:
        return None
    return {
        "url": url,
        "etag": str(raw.get("etag") or ""),
        "last_modified": str(raw.get("last_modified") or ""),
        "synced_hash": str(raw.get("synced_hash") or ""),
        "checked_at": str(raw.get("checked_at") or ""),
        "updated_at": str(raw.get("updated_at") or ""),
        "error": str(raw.get("error") or ""),
        "auto": bool(raw.get("auto", True)),
        "detached": bool(raw.get("detached", False)),
    }


def normalize_remote_presets(data: object) -> dict[str, Any]:
    raw = as_dict(data)
    result: dict[str, Any] = {}
    for scope in ("winws2", "winws1"):
        scope_bindings: dict[str, Any] = {}
        for file_name, binding in as_dict(raw.get(scope)).items():
            key = str(file_name or "").strip()
            normalized = _normalize_remote_preset_binding(binding)
            if key and normalized is not None:
                scope_bindings[key] = normalized
        result[scope] = scope_bindings
    return result


def normalize_probe_gate(data: object) -> dict[str, Any]:
    last_run: dict[str, float] = {}
    for key, value in as_dict(as_dict(data).get("last_run")).items():
        name = str(key or "").strip()
        try:
            when = float(value)
        except (TypeError, ValueError):
            continue
        if name and when > 0:
            last_run[name] = when
    return {"last_run": last_run}


def normalize_settings(data: object) -> dict[str, Any]:
    raw = as_dict(data)
    return {
        "version": schema.SETTINGS_VERSION,
        "program": normalize_program(raw.get("program")),
        "window": normalize_window(raw.get("window")),
        "appearance": normalize_appearance(raw.get("appearance")),
        "warnings": normalize_warnings(raw.get("warnings")),
        "telegram_proxy": normalize_telegram_proxy(raw.get("telegram_proxy")),
        "dns": normalize_dns(raw.get("dns")),
        "hosts": normalize_hosts(raw.get("hosts")),
        "ui_state": normalize_ui_state(raw.get("ui_state")),
        "profile_strategy_state": normalize_profile_strategy_state(raw.get("profile_strategy_state")),
        "user_profiles": normalize_user_profiles(raw.get("user_profiles")),
        "user_fakes": normalize_user_fakes(raw.get("user_fakes")),
        "orchestra": normalize_orchestra(raw.get("orchestra")),
        "updater": normalize_updater(raw.get("updater")),
        "blockcheck": normalize_blockcheck(raw.get("blockcheck")),
        "folders": normalize_folders(raw.get("folders")),
        "profile_identity": normalize_profile_identity(raw.get("profile_identity")),
        "remote_presets": normalize_remote_presets(raw.get("remote_presets")),
        "probe_gate": normalize_probe_gate(raw.get("probe_gate")),
    }
