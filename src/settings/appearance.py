from __future__ import annotations

from dataclasses import dataclass
import threading

from settings import schema
from utils.hidden_errors import hidden_error


def normalize_language(language: str | None) -> str:
    candidate = str(language or schema.default_appearance()["ui_language"]).strip().lower()
    if candidate in schema.VALID_UI_LANGUAGES:
        return candidate
    return schema.default_appearance()["ui_language"]


def normalize_sidebar_icon_style(style: str | None) -> str:
    candidate = str(style or schema.default_appearance()["sidebar_icon_style"]).strip().lower()
    if candidate in schema.VALID_SIDEBAR_ICON_STYLES:
        return candidate
    return str(schema.default_appearance()["sidebar_icon_style"])


@dataclass(slots=True)
class AppearanceDisplayModePlan:
    requested_mode: str
    effective_mode: str


@dataclass(slots=True)
class AppearanceUiLanguagePlan:
    language: str


@dataclass(slots=True)
class AppearanceBackgroundPresetPlan:
    preset: str


@dataclass(slots=True)
class AppearanceOpacityPlan:
    value: int


@dataclass(slots=True)
class AppearanceTogglePlan:
    enabled: bool


@dataclass(slots=True)
class AppearanceSidebarIconStylePlan:
    style: str


@dataclass(slots=True)
class AppearanceAccentColorPlan:
    hex_color: str | None


@dataclass(slots=True)
class AppearanceTintedSettingsPlan:
    follow_windows_accent: bool
    tinted_background: bool
    tinted_intensity: int


@dataclass(slots=True)
class AppearanceRknBackgroundPlan:
    value: str | None


@dataclass(slots=True)
class AppearancePremiumEffectsPlan:
    garland_enabled: bool
    snowflakes_enabled: bool


# Фоны, доступные только с Premium.
PREMIUM_BACKGROUND_PRESETS = frozenset({"amoled", "rkn_chan"})


@dataclass(frozen=True, slots=True)
class AppearancePremiumAccess:
    """Что разрешено в оформлении при текущем статусе подписки.

    premium_allowed — можно показывать и применять Premium-фон и эффекты.
    reset_saved_premium — сохранённые Premium-настройки нужно сбросить
    (только когда сервер уже подтвердил бесплатную версию).
    """

    premium_allowed: bool
    reset_saved_premium: bool


@dataclass(slots=True)
class AppearancePageInitialStatePlan:
    display_mode: str
    ui_language: str
    background_preset: str
    rkn_background: str | None
    window_opacity: int
    accent_color: str | None
    follow_windows_accent: bool
    tinted_background: bool
    tinted_intensity: int
    animations_enabled: bool
    smooth_scroll_enabled: bool
    editor_smooth_scroll_enabled: bool
    sidebar_icon_style: str
    garland_enabled: bool
    snowflakes_enabled: bool
    live_animations_enabled: bool = True


_warmed_page_initial_state_lock = threading.Lock()
_warmed_page_initial_state_cache: AppearancePageInitialStatePlan | None = None
_warmed_ui_language_lock = threading.Lock()
_warmed_ui_language_cache: str | None = None
_warmed_rkn_background_lock = threading.Lock()
_warmed_rkn_background_cache: str | None = None
_warmed_background_preset_lock = threading.Lock()
_warmed_background_preset_cache: str | None = None
_warmed_window_opacity_lock = threading.Lock()
_warmed_window_opacity_cache: int | None = None
_warmed_accent_color_lock = threading.Lock()
_warmed_accent_color_cache: str | None = None
_warmed_tinted_settings_lock = threading.Lock()
_warmed_tinted_settings_cache: AppearanceTintedSettingsPlan | None = None
_warmed_animations_enabled_lock = threading.Lock()
_warmed_animations_enabled_cache: bool | None = None
_warmed_smooth_scroll_enabled_lock = threading.Lock()
_warmed_smooth_scroll_enabled_cache: bool | None = None
_warmed_editor_smooth_scroll_enabled_lock = threading.Lock()
_warmed_editor_smooth_scroll_enabled_cache: bool | None = None
_warmed_live_animations_enabled_lock = threading.Lock()
_warmed_live_animations_enabled_cache: bool | None = None
_warmed_sidebar_icon_style_lock = threading.Lock()
_warmed_sidebar_icon_style_cache: str | None = None
_warmed_premium_effects_lock = threading.Lock()
_warmed_premium_effects_cache: AppearancePremiumEffectsPlan | None = None


def store_warmed_ui_language(language: str | None) -> None:
    global _warmed_ui_language_cache
    with _warmed_ui_language_lock:
        _warmed_ui_language_cache = normalize_language(language)


def peek_warmed_ui_language() -> str | None:
    with _warmed_ui_language_lock:
        return _warmed_ui_language_cache


def clear_warmed_ui_language_cache() -> None:
    global _warmed_ui_language_cache
    with _warmed_ui_language_lock:
        _warmed_ui_language_cache = None


def store_warmed_rkn_background(value: str | None) -> None:
    global _warmed_rkn_background_cache
    normalized = str(value or "").strip().replace("\\", "/") or None
    with _warmed_rkn_background_lock:
        _warmed_rkn_background_cache = normalized


def peek_warmed_rkn_background() -> str | None:
    with _warmed_rkn_background_lock:
        return _warmed_rkn_background_cache


def clear_warmed_rkn_background_cache() -> None:
    global _warmed_rkn_background_cache
    with _warmed_rkn_background_lock:
        _warmed_rkn_background_cache = None


def store_warmed_background_preset(preset: str | None) -> None:
    global _warmed_background_preset_cache
    default = str(schema.default_appearance()["background_preset"])
    normalized = str(preset or default).strip() or default
    if normalized not in schema.VALID_BACKGROUND_PRESETS:
        normalized = default
    with _warmed_background_preset_lock:
        _warmed_background_preset_cache = normalized


def peek_warmed_background_preset() -> str | None:
    with _warmed_background_preset_lock:
        return _warmed_background_preset_cache


def clear_warmed_background_preset_cache() -> None:
    global _warmed_background_preset_cache
    with _warmed_background_preset_lock:
        _warmed_background_preset_cache = None


def store_warmed_window_opacity(value: int | None) -> None:
    global _warmed_window_opacity_cache
    default = int(schema.default_window()["opacity"])
    try:
        normalized = int(default if value is None else value)
    except Exception:
        hidden_error()
        normalized = default
    normalized = max(0, min(100, normalized))
    with _warmed_window_opacity_lock:
        _warmed_window_opacity_cache = normalized


def peek_warmed_window_opacity() -> int | None:
    with _warmed_window_opacity_lock:
        return _warmed_window_opacity_cache


def clear_warmed_window_opacity_cache() -> None:
    global _warmed_window_opacity_cache
    with _warmed_window_opacity_lock:
        _warmed_window_opacity_cache = None


def store_warmed_accent_color(hex_color: str | None) -> None:
    global _warmed_accent_color_cache
    normalized = str(hex_color or "").strip() or None
    with _warmed_accent_color_lock:
        _warmed_accent_color_cache = normalized


def peek_warmed_accent_color() -> str | None:
    with _warmed_accent_color_lock:
        return _warmed_accent_color_cache


def clear_warmed_accent_color_cache() -> None:
    global _warmed_accent_color_cache
    with _warmed_accent_color_lock:
        _warmed_accent_color_cache = None


def store_warmed_tinted_settings(
    follow_windows_accent: bool | None,
    tinted_background: bool | None,
    tinted_intensity: int | None,
) -> None:
    global _warmed_tinted_settings_cache
    defaults = schema.default_appearance()
    try:
        intensity = int(defaults["tinted_background_intensity"] if tinted_intensity is None else tinted_intensity)
    except Exception:
        hidden_error()
        intensity = int(defaults["tinted_background_intensity"])
    plan = AppearanceTintedSettingsPlan(
        follow_windows_accent=(
            bool(defaults["follow_windows_accent"])
            if follow_windows_accent is None
            else bool(follow_windows_accent)
        ),
        tinted_background=(
            bool(defaults["tinted_background"])
            if tinted_background is None
            else bool(tinted_background)
        ),
        tinted_intensity=max(0, min(schema.MAX_TINTED_INTENSITY, intensity)),
    )
    with _warmed_tinted_settings_lock:
        _warmed_tinted_settings_cache = plan


def peek_warmed_tinted_settings() -> AppearanceTintedSettingsPlan | None:
    with _warmed_tinted_settings_lock:
        return _warmed_tinted_settings_cache


def clear_warmed_tinted_settings_cache() -> None:
    global _warmed_tinted_settings_cache
    with _warmed_tinted_settings_lock:
        _warmed_tinted_settings_cache = None


def store_warmed_animations_enabled(enabled: bool | None) -> None:
    global _warmed_animations_enabled_cache
    normalized = bool(schema.default_appearance()["animations_enabled"]) if enabled is None else bool(enabled)
    with _warmed_animations_enabled_lock:
        _warmed_animations_enabled_cache = normalized


def peek_warmed_animations_enabled() -> bool | None:
    with _warmed_animations_enabled_lock:
        return _warmed_animations_enabled_cache


def clear_warmed_animations_enabled_cache() -> None:
    global _warmed_animations_enabled_cache
    with _warmed_animations_enabled_lock:
        _warmed_animations_enabled_cache = None


def store_warmed_smooth_scroll_enabled(enabled: bool | None) -> None:
    global _warmed_smooth_scroll_enabled_cache
    normalized = bool(schema.default_appearance()["smooth_scroll_enabled"]) if enabled is None else bool(enabled)
    with _warmed_smooth_scroll_enabled_lock:
        _warmed_smooth_scroll_enabled_cache = normalized


def peek_warmed_smooth_scroll_enabled() -> bool | None:
    with _warmed_smooth_scroll_enabled_lock:
        return _warmed_smooth_scroll_enabled_cache


def clear_warmed_smooth_scroll_enabled_cache() -> None:
    global _warmed_smooth_scroll_enabled_cache
    with _warmed_smooth_scroll_enabled_lock:
        _warmed_smooth_scroll_enabled_cache = None


def store_warmed_editor_smooth_scroll_enabled(enabled: bool | None) -> None:
    global _warmed_editor_smooth_scroll_enabled_cache
    normalized = bool(schema.default_appearance()["editor_smooth_scroll_enabled"]) if enabled is None else bool(enabled)
    with _warmed_editor_smooth_scroll_enabled_lock:
        _warmed_editor_smooth_scroll_enabled_cache = normalized


def peek_warmed_editor_smooth_scroll_enabled() -> bool | None:
    with _warmed_editor_smooth_scroll_enabled_lock:
        return _warmed_editor_smooth_scroll_enabled_cache


def clear_warmed_editor_smooth_scroll_enabled_cache() -> None:
    global _warmed_editor_smooth_scroll_enabled_cache
    with _warmed_editor_smooth_scroll_enabled_lock:
        _warmed_editor_smooth_scroll_enabled_cache = None


def store_warmed_live_animations_enabled(enabled: bool | None) -> None:
    global _warmed_live_animations_enabled_cache
    normalized = bool(schema.default_appearance()["live_animations_enabled"]) if enabled is None else bool(enabled)
    with _warmed_live_animations_enabled_lock:
        _warmed_live_animations_enabled_cache = normalized


def peek_warmed_live_animations_enabled() -> bool | None:
    with _warmed_live_animations_enabled_lock:
        return _warmed_live_animations_enabled_cache


def clear_warmed_live_animations_enabled_cache() -> None:
    global _warmed_live_animations_enabled_cache
    with _warmed_live_animations_enabled_lock:
        _warmed_live_animations_enabled_cache = None


def store_warmed_sidebar_icon_style(style: str | None) -> None:
    global _warmed_sidebar_icon_style_cache
    with _warmed_sidebar_icon_style_lock:
        _warmed_sidebar_icon_style_cache = normalize_sidebar_icon_style(style)


def peek_warmed_sidebar_icon_style() -> str | None:
    with _warmed_sidebar_icon_style_lock:
        return _warmed_sidebar_icon_style_cache


def clear_warmed_sidebar_icon_style_cache() -> None:
    global _warmed_sidebar_icon_style_cache
    with _warmed_sidebar_icon_style_lock:
        _warmed_sidebar_icon_style_cache = None


def store_warmed_premium_effects(garland_enabled: bool | None, snowflakes_enabled: bool | None) -> None:
    global _warmed_premium_effects_cache
    defaults = schema.default_appearance()
    plan = AppearancePremiumEffectsPlan(
        garland_enabled=bool(defaults["garland_enabled"]) if garland_enabled is None else bool(garland_enabled),
        snowflakes_enabled=bool(defaults["snowflakes_enabled"]) if snowflakes_enabled is None else bool(snowflakes_enabled),
    )
    with _warmed_premium_effects_lock:
        _warmed_premium_effects_cache = plan


def peek_warmed_premium_effects() -> AppearancePremiumEffectsPlan | None:
    with _warmed_premium_effects_lock:
        return _warmed_premium_effects_cache


def clear_warmed_premium_effects_cache() -> None:
    global _warmed_premium_effects_cache
    with _warmed_premium_effects_lock:
        _warmed_premium_effects_cache = None


def store_warmed_page_initial_state(state: AppearancePageInitialStatePlan) -> None:
    global _warmed_page_initial_state_cache
    with _warmed_page_initial_state_lock:
        _warmed_page_initial_state_cache = state
    store_warmed_ui_language(state.ui_language)
    store_warmed_background_preset(state.background_preset)
    store_warmed_window_opacity(state.window_opacity)
    store_warmed_accent_color(state.accent_color)
    store_warmed_tinted_settings(state.follow_windows_accent, state.tinted_background, state.tinted_intensity)
    store_warmed_rkn_background(state.rkn_background)
    store_warmed_animations_enabled(state.animations_enabled)
    store_warmed_smooth_scroll_enabled(state.smooth_scroll_enabled)
    store_warmed_editor_smooth_scroll_enabled(state.editor_smooth_scroll_enabled)
    store_warmed_live_animations_enabled(state.live_animations_enabled)
    store_warmed_sidebar_icon_style(state.sidebar_icon_style)
    store_warmed_premium_effects(state.garland_enabled, state.snowflakes_enabled)


def clear_warmed_page_initial_state_cache() -> None:
    global _warmed_page_initial_state_cache
    with _warmed_page_initial_state_lock:
        _warmed_page_initial_state_cache = None


def consume_warmed_page_initial_state() -> AppearancePageInitialStatePlan | None:
    global _warmed_page_initial_state_cache
    with _warmed_page_initial_state_lock:
        state = _warmed_page_initial_state_cache
        _warmed_page_initial_state_cache = None
        return state


def build_default_page_initial_state() -> AppearancePageInitialStatePlan:
    appearance_defaults = schema.default_appearance()
    window_defaults = schema.default_window()
    return AppearancePageInitialStatePlan(
        display_mode=str(appearance_defaults["display_mode"]),
        ui_language=normalize_language(str(appearance_defaults["ui_language"])),
        background_preset=str(appearance_defaults["background_preset"]),
        rkn_background=None,
        window_opacity=int(window_defaults["opacity"]),
        accent_color=None,
        follow_windows_accent=bool(appearance_defaults["follow_windows_accent"]),
        tinted_background=bool(appearance_defaults["tinted_background"]),
        tinted_intensity=int(appearance_defaults["tinted_background_intensity"]),
        animations_enabled=bool(appearance_defaults["animations_enabled"]),
        smooth_scroll_enabled=bool(appearance_defaults["smooth_scroll_enabled"]),
        editor_smooth_scroll_enabled=bool(appearance_defaults["editor_smooth_scroll_enabled"]),
        live_animations_enabled=bool(appearance_defaults["live_animations_enabled"]),
        sidebar_icon_style=normalize_sidebar_icon_style(str(appearance_defaults["sidebar_icon_style"])),
        garland_enabled=bool(appearance_defaults["garland_enabled"]),
        snowflakes_enabled=bool(appearance_defaults["snowflakes_enabled"]),
    )


def _plan_str(values: dict, key: str, default: str) -> str:
    return str(values.get(key) or default)


def _plan_bool(values: dict, key: str, default: bool) -> bool:
    return bool(values.get(key, default))


def _plan_int(values: dict, key: str, default: int) -> int:
    try:
        return int(values.get(key, default))
    except Exception:
        hidden_error()
        return int(default)


def _plan_nullable_str(values: dict, key: str) -> str | None:
    value = values.get(key)
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def load_page_initial_state() -> AppearancePageInitialStatePlan:
    appearance_defaults = schema.default_appearance()
    window_defaults = schema.default_window()
    try:
        from settings.store import read_settings

        data = read_settings()
        appearance = dict(data.get("appearance") or {})
        window = dict(data.get("window") or {})
    except Exception:
        hidden_error()
        appearance = {}
        window = {}

    return AppearancePageInitialStatePlan(
        display_mode=_plan_str(appearance, "display_mode", appearance_defaults["display_mode"]),
        ui_language=normalize_language(_plan_str(appearance, "ui_language", appearance_defaults["ui_language"])),
        background_preset=_plan_str(appearance, "background_preset", appearance_defaults["background_preset"]),
        rkn_background=_plan_nullable_str(appearance, "rkn_background"),
        window_opacity=_plan_int(window, "opacity", int(window_defaults["opacity"])),
        accent_color=_plan_nullable_str(appearance, "accent_color"),
        follow_windows_accent=_plan_bool(appearance, "follow_windows_accent", bool(appearance_defaults["follow_windows_accent"])),
        tinted_background=_plan_bool(appearance, "tinted_background", bool(appearance_defaults["tinted_background"])),
        tinted_intensity=_plan_int(appearance, "tinted_background_intensity", int(appearance_defaults["tinted_background_intensity"])),
        animations_enabled=_plan_bool(appearance, "animations_enabled", bool(appearance_defaults["animations_enabled"])),
        smooth_scroll_enabled=_plan_bool(appearance, "smooth_scroll_enabled", bool(appearance_defaults["smooth_scroll_enabled"])),
        editor_smooth_scroll_enabled=_plan_bool(appearance, "editor_smooth_scroll_enabled", bool(appearance_defaults["editor_smooth_scroll_enabled"])),
        live_animations_enabled=_plan_bool(appearance, "live_animations_enabled", bool(appearance_defaults["live_animations_enabled"])),
        sidebar_icon_style=normalize_sidebar_icon_style(
            _plan_str(appearance, "sidebar_icon_style", appearance_defaults["sidebar_icon_style"])
        ),
        garland_enabled=_plan_bool(appearance, "garland_enabled", bool(appearance_defaults["garland_enabled"])),
        snowflakes_enabled=_plan_bool(appearance, "snowflakes_enabled", bool(appearance_defaults["snowflakes_enabled"])),
    )


def warm_page_initial_state_cache() -> AppearancePageInitialStatePlan:
    state = load_page_initial_state()
    store_warmed_page_initial_state(state)
    return state


def load_display_mode() -> str:
    try:
        from settings.store import get_display_mode

        return str(get_display_mode() or "dark")
    except Exception:
        hidden_error()
        return "dark"

def save_display_mode(mode: str) -> AppearanceDisplayModePlan:
    effective_mode = str(mode or "dark")
    from settings.store import get_display_mode, set_display_mode

    set_display_mode(mode)
    effective_mode = str(get_display_mode() or effective_mode)
    return AppearanceDisplayModePlan(
        requested_mode=str(mode or "dark"),
        effective_mode=effective_mode,
    )

def load_ui_language() -> AppearanceUiLanguagePlan:
    try:
        from settings.store import get_ui_language

        lang = normalize_language(get_ui_language())
    except Exception:
        hidden_error()
        lang = "ru"
    return AppearanceUiLanguagePlan(language=lang)

def save_ui_language(language: str) -> AppearanceUiLanguagePlan:
    lang = normalize_language(language)
    from settings.store import set_ui_language

    set_ui_language(lang)
    store_warmed_ui_language(lang)
    return AppearanceUiLanguagePlan(language=lang)

def load_background_preset() -> AppearanceBackgroundPresetPlan:
    try:
        from settings.store import get_background_preset

        preset = str(get_background_preset() or "standard")
    except Exception:
        hidden_error()
        preset = "standard"
    return AppearanceBackgroundPresetPlan(preset=preset)

def save_background_preset(preset: str) -> AppearanceBackgroundPresetPlan:
    normalized = str(preset or "standard")
    from settings.store import set_background_preset

    set_background_preset(normalized)
    store_warmed_background_preset(normalized)
    return AppearanceBackgroundPresetPlan(preset=normalized)

def load_window_opacity() -> AppearanceOpacityPlan:
    try:
        from settings.store import get_window_opacity

        value = int(get_window_opacity())
    except Exception:
        hidden_error()
        value = 100
    return AppearanceOpacityPlan(value=value)

def save_window_opacity(value: int) -> AppearanceOpacityPlan:
    normalized = int(value)
    from settings.store import set_window_opacity

    set_window_opacity(normalized)
    store_warmed_window_opacity(normalized)
    return AppearanceOpacityPlan(value=normalized)

def load_animations_enabled() -> AppearanceTogglePlan:
    try:
        from settings.store import get_animations_enabled

        enabled = bool(get_animations_enabled())
    except Exception:
        hidden_error()
        enabled = False
    return AppearanceTogglePlan(enabled=enabled)

def save_animations_enabled(enabled: bool) -> AppearanceTogglePlan:
    from settings.store import set_animations_enabled

    set_animations_enabled(bool(enabled))
    store_warmed_animations_enabled(bool(enabled))
    return AppearanceTogglePlan(enabled=bool(enabled))

def load_smooth_scroll_enabled() -> AppearanceTogglePlan:
    try:
        from settings.store import get_smooth_scroll_enabled

        enabled = bool(get_smooth_scroll_enabled())
    except Exception:
        hidden_error()
        enabled = False
    return AppearanceTogglePlan(enabled=enabled)

def save_smooth_scroll_enabled(enabled: bool) -> AppearanceTogglePlan:
    from settings.store import set_smooth_scroll_enabled

    set_smooth_scroll_enabled(bool(enabled))
    store_warmed_smooth_scroll_enabled(bool(enabled))
    return AppearanceTogglePlan(enabled=bool(enabled))

def load_editor_smooth_scroll_enabled() -> AppearanceTogglePlan:
    try:
        from settings.store import get_editor_smooth_scroll_enabled

        enabled = bool(get_editor_smooth_scroll_enabled())
    except Exception:
        hidden_error()
        enabled = False
    return AppearanceTogglePlan(enabled=enabled)

def save_editor_smooth_scroll_enabled(enabled: bool) -> AppearanceTogglePlan:
    from settings.store import set_editor_smooth_scroll_enabled

    set_editor_smooth_scroll_enabled(bool(enabled))
    store_warmed_editor_smooth_scroll_enabled(bool(enabled))
    return AppearanceTogglePlan(enabled=bool(enabled))

def save_live_animations_enabled(enabled: bool) -> AppearanceTogglePlan:
    from settings.store import set_live_animations_enabled

    set_live_animations_enabled(bool(enabled))
    store_warmed_live_animations_enabled(bool(enabled))
    return AppearanceTogglePlan(enabled=bool(enabled))


def load_sidebar_icon_style() -> AppearanceSidebarIconStylePlan:
    try:
        from settings.store import get_sidebar_icon_style

        style = normalize_sidebar_icon_style(get_sidebar_icon_style())
    except Exception:
        hidden_error()
        style = normalize_sidebar_icon_style(None)
    return AppearanceSidebarIconStylePlan(style=style)


def save_sidebar_icon_style(style: str) -> AppearanceSidebarIconStylePlan:
    normalized = normalize_sidebar_icon_style(style)
    from settings.store import set_sidebar_icon_style

    set_sidebar_icon_style(normalized)
    store_warmed_sidebar_icon_style(normalized)
    return AppearanceSidebarIconStylePlan(style=normalized)


def load_accent_color() -> AppearanceAccentColorPlan:
    """Акцент при запуске: сохранённый, а при «Акцент из Windows» — нынешний акцент системы.

    Сохранённый цвет остаётся прежним, пока человек не открыл страницу
    оформления: без этого программа красилась бы в цвет, который Windows
    давно сменила, хотя переключатель включён.
    """
    try:
        from settings.store import get_accent_color

        hex_color = get_accent_color()
    except Exception:
        hidden_error()
        hex_color = None
    try:
        from settings.store import get_follow_windows_accent, get_windows_system_accent

        if get_follow_windows_accent():
            hex_color = get_windows_system_accent() or hex_color
    except Exception:
        hidden_error()
    return AppearanceAccentColorPlan(hex_color=hex_color)

def save_accent_color(hex_color: str) -> AppearanceAccentColorPlan:
    normalized = str(hex_color or "").strip()
    from settings.store import set_accent_color

    if normalized:
        set_accent_color(normalized)
    store_warmed_accent_color(normalized or None)
    return AppearanceAccentColorPlan(hex_color=normalized or None)

def load_tinted_settings() -> AppearanceTintedSettingsPlan:
    try:
        from settings.store import (
            get_follow_windows_accent,
            get_tinted_background,
            get_tinted_background_intensity,
        )

        follow = bool(get_follow_windows_accent())
        tinted = bool(get_tinted_background())
        intensity = int(get_tinted_background_intensity())
    except Exception:
        hidden_error()
        follow = False
        tinted = False
        intensity = 50
    return AppearanceTintedSettingsPlan(
        follow_windows_accent=follow,
        tinted_background=tinted,
        tinted_intensity=intensity,
    )

def save_follow_windows_accent(enabled: bool) -> AppearanceTogglePlan:
    from settings.store import set_follow_windows_accent

    set_follow_windows_accent(bool(enabled))
    current = peek_warmed_tinted_settings()
    store_warmed_tinted_settings(
        bool(enabled),
        None if current is None else current.tinted_background,
        None if current is None else current.tinted_intensity,
    )
    return AppearanceTogglePlan(enabled=bool(enabled))

def save_tinted_background(enabled: bool) -> AppearanceTogglePlan:
    from settings.store import set_tinted_background

    set_tinted_background(bool(enabled))
    current = peek_warmed_tinted_settings()
    store_warmed_tinted_settings(
        None if current is None else current.follow_windows_accent,
        bool(enabled),
        None if current is None else current.tinted_intensity,
    )
    return AppearanceTogglePlan(enabled=bool(enabled))

def save_tinted_background_intensity(value: int) -> AppearanceOpacityPlan:
    normalized = max(0, min(schema.MAX_TINTED_INTENSITY, int(value)))
    from settings.store import set_tinted_background_intensity

    set_tinted_background_intensity(normalized)
    current = peek_warmed_tinted_settings()
    store_warmed_tinted_settings(
        None if current is None else current.follow_windows_accent,
        None if current is None else current.tinted_background,
        normalized,
    )
    return AppearanceOpacityPlan(value=normalized)

def load_windows_system_accent() -> AppearanceAccentColorPlan:
    try:
        from settings.store import get_windows_system_accent

        hex_color = get_windows_system_accent()
    except Exception:
        hidden_error()
        hex_color = None
    return AppearanceAccentColorPlan(hex_color=hex_color)

def load_rkn_background() -> AppearanceRknBackgroundPlan:
    try:
        from settings.store import get_rkn_background

        value = get_rkn_background()
    except Exception:
        hidden_error()
        value = None
    return AppearanceRknBackgroundPlan(value=value)

def save_rkn_background(value: str | None) -> AppearanceRknBackgroundPlan:
    normalized = str(value).strip().replace("\\", "/") if value is not None else None
    from settings.store import set_rkn_background

    set_rkn_background(normalized)
    store_warmed_rkn_background(normalized)
    return AppearanceRknBackgroundPlan(value=normalized or None)

def load_premium_effects() -> AppearancePremiumEffectsPlan:
    try:
        from settings.store import get_garland_enabled, get_snowflakes_enabled

        garland = bool(get_garland_enabled())
        snowflakes = bool(get_snowflakes_enabled())
    except Exception:
        hidden_error()
        garland = False
        snowflakes = False
    return AppearancePremiumEffectsPlan(
        garland_enabled=garland,
        snowflakes_enabled=snowflakes,
    )

def save_garland_enabled(enabled: bool) -> AppearanceTogglePlan:
    from settings.store import set_garland_enabled

    set_garland_enabled(bool(enabled))
    current = peek_warmed_premium_effects()
    store_warmed_premium_effects(bool(enabled), None if current is None else current.snowflakes_enabled)
    return AppearanceTogglePlan(enabled=bool(enabled))

def save_snowflakes_enabled(enabled: bool) -> AppearanceTogglePlan:
    from settings.store import set_snowflakes_enabled

    set_snowflakes_enabled(bool(enabled))
    current = peek_warmed_premium_effects()
    store_warmed_premium_effects(None if current is None else current.garland_enabled, bool(enabled))
    return AppearanceTogglePlan(enabled=bool(enabled))

def resolve_premium_access(*, subscription_known: bool, is_premium: bool) -> AppearancePremiumAccess:
    """Единое правило Premium для оформления: его используют и окно, и страница."""
    if not subscription_known:
        # Первая проверка ещё не завершилась: показываем последнее сохранённое
        # и ничего не сбрасываем, иначе у Premium-пользователя пропали бы фон и эффекты.
        return AppearancePremiumAccess(premium_allowed=True, reset_saved_premium=False)
    if is_premium:
        return AppearancePremiumAccess(premium_allowed=True, reset_saved_premium=False)
    return AppearancePremiumAccess(premium_allowed=False, reset_saved_premium=True)


def effective_background_preset(saved_preset: str | None, access: AppearancePremiumAccess) -> str:
    preset = str(saved_preset or "standard")
    if preset in PREMIUM_BACKGROUND_PRESETS and not access.premium_allowed:
        return "standard"
    return preset


def effective_holiday_effects(
    saved: AppearancePremiumEffectsPlan,
    *,
    animations_enabled: bool,
    access: AppearancePremiumAccess,
) -> AppearancePremiumEffectsPlan:
    """Какие праздничные эффекты реально показывать в окне."""
    allowed = bool(access.premium_allowed) and bool(animations_enabled)
    return AppearancePremiumEffectsPlan(
        garland_enabled=allowed and bool(saved.garland_enabled),
        snowflakes_enabled=allowed and bool(saved.snowflakes_enabled),
    )


_hidden_premium_look = ""


def store_warmed_hidden_premium_look(value: object) -> None:
    global _hidden_premium_look
    _hidden_premium_look = str(value or "").strip()


def has_hidden_premium_look() -> bool:
    """Есть ли оформление, снятое при конце тарифа: его пора вернуть, как только Premium снова действует."""
    return bool(_hidden_premium_look)


def reset_premium_appearance() -> AppearancePremiumEffectsPlan:
    """Снимает в базе Premium-фон и эффекты у бесплатной версии (они запоминаются до оплаты).

    Кэш обновляется только после успешной записи. Возвращает итоговые эффекты.
    """
    from settings.store import reset_premium_appearance as _reset_in_store

    return _warm_premium_look(_reset_in_store())


def restore_premium_appearance() -> AppearancePremiumEffectsPlan:
    """Возвращает снятое Premium-оформление: тариф оплачен."""
    from settings.store import restore_premium_appearance as _restore_in_store

    return _warm_premium_look(_restore_in_store())


def _warm_premium_look(appearance: dict) -> AppearancePremiumEffectsPlan:
    store_warmed_background_preset(appearance.get("background_preset"))
    store_warmed_premium_effects(appearance.get("garland_enabled"), appearance.get("snowflakes_enabled"))
    store_warmed_hidden_premium_look(appearance.get("hidden_premium_look"))
    return AppearancePremiumEffectsPlan(
        garland_enabled=bool(appearance.get("garland_enabled")),
        snowflakes_enabled=bool(appearance.get("snowflakes_enabled")),
    )


def save_appearance(action: str, value=None):
    """Одна настройка оформления по имени: им пользуются страница, трей и команда look set."""
    if action == "accent_color":
        return {"accent": save_accent_color(str(value or "")), "tinted": load_tinted_settings()}
    if action == "animations_enabled":
        return {"animations": save_animations_enabled(bool(value)), "editor_smooth_scroll": load_editor_smooth_scroll_enabled()}
    save = _SAVE_BY_ACTION.get(str(action or ""))
    if save is None:
        raise ValueError(f"Неизвестная настройка внешнего вида: {action}")
    return save(value)


_SAVE_BY_ACTION = {
    "display_mode": lambda value: save_display_mode(str(value or "dark")),
    "ui_language": lambda value: save_ui_language(str(value or "")),
    "background_preset": lambda value: save_background_preset(str(value or "standard")),
    "rkn_background": lambda value: save_rkn_background(value),
    "window_opacity": lambda value: save_window_opacity(int(value or 0)),
    "snowflakes_enabled": lambda value: save_snowflakes_enabled(bool(value)),
    "garland_enabled": lambda value: save_garland_enabled(bool(value)),
    "follow_windows_accent": lambda value: save_follow_windows_accent(bool(value)),
    "tinted_background": lambda value: save_tinted_background(bool(value)),
    "tinted_intensity": lambda value: save_tinted_background_intensity(int(value or 0)),
    "smooth_scroll_enabled": lambda value: save_smooth_scroll_enabled(bool(value)),
    "editor_smooth_scroll_enabled": lambda value: save_editor_smooth_scroll_enabled(bool(value)),
    "live_animations_enabled": lambda value: save_live_animations_enabled(bool(value)),
    "sidebar_icon_style": lambda value: save_sidebar_icon_style(str(value or "standard")),
}
